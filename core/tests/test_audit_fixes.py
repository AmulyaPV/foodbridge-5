"""Regression tests for FoodBridge audit fixes and end-to-end Phase 3 verification."""
from decimal import Decimal
import json
import threading

from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import OperationalError, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User, Verification
from core.exceptions import FoodBridgeError
from core.handover_service import confirm_handover, derive_code
from core.listings_service import create_listing
from core.models import (
    FoodListing,
    ListingStatus,
    Notification,
    PickupProposal,
    PickupRecord,
    PickupRequest,
    RequestStatus,
)
from core.requests_service import (
    confirm_request,
    create_request,
    decide_request,
    respond_to_proposal,
    transition_request_status,
)
from core.testing import PASSWORD, create_admin, create_hotel, create_individual, create_ngo


def _local(dt):
    return timezone.localtime(dt).strftime("%Y-%m-%dT%H:%M")


def _open_listing(listing):
    FoodListing.objects.filter(pk=listing.pk).update(created_at=timezone.now() - timezone.timedelta(minutes=20))
    listing.refresh_from_db()


class MultiItemListingTotalTests(TestCase):
    def setUp(self):
        self.hotel = create_hotel(approved=True)

    def test_listing_create_computes_total_servings_from_items(self):
        client = Client()
        client.force_login(self.hotel)
        now = timezone.now()
        resp = client.post(
            reverse("core:listing_create"),
            {
                "title": "Lunch Combo",
                "total_servings": "999",  # mismatched client value should be overridden server-side
                "pickup_window_start": _local(now + timezone.timedelta(minutes=10)),
                "pickup_window_end": _local(now + timezone.timedelta(hours=2)),
                "safe_until": _local(now + timezone.timedelta(hours=4)),
                "items-TOTAL_FORMS": "2",
                "items-INITIAL_FORMS": "0",
                "items-MIN_NUM_FORMS": "1",
                "items-MAX_NUM_FORMS": "1000",
                "items-0-name": "Veg Pulao",
                "items-0-category": "veg",
                "items-0-quantity": "60",
                "items-0-unit": "servings",
                "items-0-cooking_time_note": "",
                "items-0-allergens_note": "",
                "items-1-name": "Raita",
                "items-1-category": "veg",
                "items-1-quantity": "40",
                "items-1-unit": "servings",
                "items-1-cooking_time_note": "",
                "items-1-allergens_note": "",
            },
        )
        self.assertEqual(resp.status_code, 302)
        listing = FoodListing.objects.get()
        self.assertEqual(listing.total_servings, 100)
        self.assertEqual(listing.servings_available, 100)


class RoleAndFirstLookAccessTests(TestCase):
    def setUp(self):
        self.hotel = create_hotel(approved=True)
        self.ngo = create_ngo(approved=True, capacity=100)
        self.indiv = create_individual(approved=True, lat=12.9720, lng=77.5950)
        now = timezone.now()
        self.listing = create_listing(
            hotel=self.hotel.profile,
            total_servings=100,
            pickup_window_start=now + timezone.timedelta(minutes=5),
            pickup_window_end=now + timezone.timedelta(hours=2),
            safe_until=now + timezone.timedelta(hours=4),
            items_data=[{"name": "Biryani", "category": "veg", "quantity": 100, "unit": "servings"}],
            photo_files=[],
        )

    def test_individual_blocked_from_posting_ui_and_urls(self):
        client = Client()
        client.force_login(self.indiv)
        dash = client.get(reverse("core:ngo_dashboard")).content.decode()
        self.assertNotIn(reverse("core:listing_create"), dash)
        self.assertEqual(client.get(reverse("core:listing_create")).status_code, 403)
        self.assertEqual(client.post(reverse("core:listing_create"), {}).status_code, 403)
        self.assertEqual(client.get(reverse("core:listing_edit", args=[self.listing.pk])).status_code, 403)
        self.assertEqual(client.get(reverse("core:listing_cancel", args=[self.listing.pk])).status_code, 403)

    def test_individual_blocked_from_request_create_during_first_look(self):
        client = Client()
        client.force_login(self.indiv)
        resp = client.post(
            reverse("core:request_create", args=[self.listing.pk]),
            {"amount": "5"},
        )
        self.assertRedirects(resp, reverse("core:ngo_dashboard"))
        self.assertEqual(PickupRequest.objects.count(), 0)

        # Once first-look ends, Individual can request up to 10 servings and saves against individual profile
        _open_listing(self.listing)
        resp = client.post(
            reverse("core:request_create", args=[self.listing.pk]),
            {"amount": "5"},
        )
        self.assertRedirects(resp, reverse("core:listing_detail", args=[self.listing.pk]))
        req = PickupRequest.objects.get()
        self.assertEqual(req.individual, self.indiv.profile)
        self.assertIsNone(req.ngo)

    def test_ngo_and_individual_requests_saved_against_correct_users(self):
        _open_listing(self.listing)
        ngo_client = Client()
        ngo_client.force_login(self.ngo)
        ngo_client.post(reverse("core:request_create", args=[self.listing.pk]), {"amount": "40"})

        ind_client = Client()
        ind_client.force_login(self.indiv)
        ind_client.post(reverse("core:request_create", args=[self.listing.pk]), {"amount": "5"})

        ngo_req = PickupRequest.objects.get(ngo=self.ngo.profile)
        ind_req = PickupRequest.objects.get(individual=self.indiv.profile)
        self.assertEqual(ngo_req.recipient_user, self.ngo)
        self.assertEqual(ind_req.recipient_user, self.indiv)


class ServingsAndProposalIntegrityTests(TestCase):
    def setUp(self):
        self.hotel = create_hotel(approved=True)
        self.ngo = create_ngo(approved=True, capacity=100)
        self.indiv = create_individual(approved=True)
        now = timezone.now()
        self.listing = create_listing(
            hotel=self.hotel.profile,
            total_servings=100,
            pickup_window_start=now + timezone.timedelta(minutes=5),
            pickup_window_end=now + timezone.timedelta(hours=2),
            safe_until=now + timezone.timedelta(hours=4),
            items_data=[
                {"name": "Rice", "category": "veg", "quantity": 60, "unit": "servings"},
                {"name": "Dal", "category": "veg", "quantity": 40, "unit": "servings"},
            ],
            photo_files=[],
        )

    def test_worked_example_100_to_40_collected_leaves_60(self):
        rice, dal = list(self.listing.items.order_by("id"))
        req = create_request(
            self.listing,
            self.ngo.profile,
            item_quantities={rice.id: 25, dal.id: 15},
        )
        confirm_request(req.pk, self.hotel)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.servings_available, 60)
        self.assertEqual(self.listing.picked_up_servings, 0)

        code = derive_code(req.pk, req.handover.salt)
        confirm_handover(req.pk, code, self.hotel)

        self.listing.refresh_from_db()
        self.assertEqual(self.listing.picked_up_servings, 40)
        self.assertEqual(self.listing.servings_available, 60)
        self.assertEqual(self.listing.uncollected_servings, 60)
        self.assertEqual(self.listing.status, ListingStatus.POSTED)

        # Re-using OTP fails
        with self.assertRaises(FoodBridgeError):
            confirm_handover(req.pk, code, self.hotel)

    def test_expired_mixed_proposal_restores_preallocated_items(self):
        rice, dal = list(self.listing.items.order_by("id"))
        req = create_request(
            self.listing,
            self.ngo.profile,
            item_quantities={rice.id: 30, dal.id: 20},
        )
        ri_rice = req.items.get(food_item=rice)
        ri_dal = req.items.get(food_item=dal)

        # Approve rice (30 allocated immediately), propose dal (10 proposed)
        decide_request(
            req.pk,
            self.hotel,
            action="partial_decide",
            item_decisions={
                ri_rice.id: {"action": "approve", "quantity": 30},
                ri_dal.id: {"action": "propose", "quantity": 10},
            },
        )
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.servings_available, 70)

        # Expire proposal
        PickupRequest.objects.filter(pk=req.pk).update(
            proposal_expires_at=timezone.now() - timezone.timedelta(minutes=5)
        )
        with self.assertRaises(FoodBridgeError):
            respond_to_proposal(req.pk, self.ngo, accept=True)

        req.refresh_from_db()
        self.listing.refresh_from_db()
        rice.refresh_from_db()
        self.assertEqual(req.status, RequestStatus.EXPIRED)
        self.assertEqual(rice.allocated_quantity, Decimal("0"))
        self.assertEqual(self.listing.servings_available, 100)

    def test_cron_command_restores_preallocated_items_on_expired_proposal(self):
        rice, dal = list(self.listing.items.order_by("id"))
        req = create_request(
            self.listing,
            self.ngo.profile,
            item_quantities={rice.id: 20, dal.id: 10},
        )
        ri_rice = req.items.get(food_item=rice)
        ri_dal = req.items.get(food_item=dal)
        decide_request(
            req.pk,
            self.hotel,
            action="partial_decide",
            item_decisions={
                ri_rice.id: {"action": "approve", "quantity": 20},
                ri_dal.id: {"action": "propose", "quantity": 5},
            },
        )
        PickupRequest.objects.filter(pk=req.pk).update(
            proposal_expires_at=timezone.now() - timezone.timedelta(minutes=1)
        )
        call_command("run_reminders_and_expiry")

        req.refresh_from_db()
        self.listing.refresh_from_db()
        rice.refresh_from_db()
        self.assertEqual(req.status, RequestStatus.EXPIRED)
        self.assertEqual(rice.allocated_quantity, Decimal("0"))
        self.assertEqual(self.listing.servings_available, 100)

    def test_invalid_partial_decide_quantity_returns_error_not_500(self):
        rice, dal = list(self.listing.items.order_by("id"))
        req = create_request(
            self.listing,
            self.ngo.profile,
            item_quantities={rice.id: 10, dal.id: 10},
        )
        ri_rice = req.items.get(food_item=rice)
        ri_dal = req.items.get(food_item=dal)
        client = Client()
        client.force_login(self.hotel)
        resp = client.post(
            reverse("core:hotel_decide_request", args=[req.pk]),
            {
                "action": "partial_decide",
                f"item_action_{ri_rice.id}": "propose",
                f"item_qty_{ri_rice.id}": "not-a-number",
                f"item_action_{ri_dal.id}": "reject",
                f"item_qty_{ri_dal.id}": "0",
            },
        )
        self.assertEqual(resp.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.status, RequestStatus.REQUESTED)


class ConcurrencyIndividualAndNGOTests(TransactionTestCase):
    def test_concurrent_confirmations_cannot_overallocate(self):
        hotel = create_hotel(approved=True)
        ngo = create_ngo(approved=True, capacity=100)
        indiv = create_individual(approved=True)
        now = timezone.now()
        listing = create_listing(
            hotel=hotel.profile,
            total_servings=10,
            pickup_window_start=now + timezone.timedelta(minutes=5),
            pickup_window_end=now + timezone.timedelta(hours=2),
            safe_until=now + timezone.timedelta(hours=4),
            items_data=[{"name": "Curry", "category": "veg", "quantity": 10, "unit": "servings"}],
            photo_files=[],
        )
        _open_listing(listing)
        r1 = create_request(listing, ngo.profile, amount=8)
        r2 = create_request(listing, indiv.profile, amount=5)

        outcomes = []

        def approve(req_id):
            try:
                confirm_request(req_id, hotel)
                outcomes.append("ok")
            except (FoodBridgeError, OperationalError):
                outcomes.append("err")
            finally:
                connection.close()

        t1 = threading.Thread(target=approve, args=(r1.pk,))
        t2 = threading.Thread(target=approve, args=(r2.pk,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        listing.refresh_from_db()
        self.assertEqual(outcomes.count("ok"), 1)
        self.assertGreaterEqual(listing.servings_available, 0)


class SecurityOTPBypassAndTrackingAPITests(TestCase):
    def setUp(self):
        self.hotel = create_hotel(approved=True, lat=None, lng=None)
        self.other_hotel = create_hotel(approved=True)
        self.ngo = create_ngo(approved=True, capacity=100)
        self.indiv = create_individual(approved=True)
        self.unverified = create_individual(approved=False)
        now = timezone.now()
        self.listing = create_listing(
            hotel=self.hotel.profile,
            total_servings=50,
            pickup_location="Gate 2, Main Road",
            pickup_window_start=now + timezone.timedelta(minutes=5),
            pickup_window_end=now + timezone.timedelta(hours=2),
            safe_until=now + timezone.timedelta(hours=4),
            items_data=[{"name": "Khichdi", "category": "veg", "quantity": 50, "unit": "servings"}],
            photo_files=[],
        )
        _open_listing(self.listing)
        self.req = create_request(self.listing, self.indiv.profile, amount=4)
        confirm_request(self.req.pk, self.hotel)

    def test_cannot_bypass_otp_via_status_update_endpoint(self):
        client = Client()
        client.force_login(self.hotel)
        resp = client.post(
            reverse("core:api_update_request_status", args=[self.req.pk]),
            data=json.dumps({"status": RequestStatus.COLLECTED}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, RequestStatus.CONFIRMED)
        self.assertFalse(PickupRecord.objects.filter(pickup_request=self.req).exists())

    def test_propose_pickup_time_idor_blocked_and_valid_works(self):
        # Unrelated NGO cannot propose pickup time on Individual's request
        stranger = Client()
        stranger.force_login(self.ngo)
        resp = stranger.post(
            reverse("core:propose_pickup_time", args=[self.req.pk]),
            {"proposed_time": "2026-12-09T15:30", "notes": "Spoofed"},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(PickupProposal.objects.count(), 0)

        # Owner Individual can propose valid pickup time without crashing
        owner = Client()
        owner.force_login(self.indiv)
        resp = owner.post(
            reverse("core:propose_pickup_time", args=[self.req.pk]),
            {"proposed_time": "2026-12-09T15:30", "notes": "Arriving by bike"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(PickupProposal.objects.count(), 1)

        # Invalid datetime redirects cleanly without 500
        bad = owner.post(
            reverse("core:propose_pickup_time", args=[self.req.pk]),
            {"proposed_time": "not-a-date"},
        )
        self.assertEqual(bad.status_code, 302)

    def test_unverified_user_blocked_from_contact_hotel_enquiry(self):
        client = Client()
        client.force_login(self.unverified)
        resp = client.get(reverse("core:contact_hotel_for_listing", args=[self.listing.pk]))
        self.assertRedirects(resp, reverse("accounts:status"))

    def test_tracking_api_returns_404_403_400_cleanly(self):
        stranger = Client()
        stranger.force_login(self.ngo)
        self.assertEqual(stranger.post(reverse("core:api_start_tracking", args=[self.req.pk])).status_code, 403)
        self.assertEqual(stranger.post(reverse("core:api_start_tracking", args=[999999])).status_code, 404)
        self.assertEqual(stranger.post(reverse("core:api_stop_tracking", args=[999999])).status_code, 404)

        owner = Client()
        owner.force_login(self.indiv)
        self.assertEqual(owner.post(reverse("core:api_start_tracking", args=[self.req.pk])).status_code, 200)
        bad_json = owner.post(
            reverse("core:api_update_location", args=[self.req.pk]),
            data="{bad-json",
            content_type="application/json",
        )
        self.assertEqual(bad_json.status_code, 400)
        self.assertEqual(
            owner.post(
                reverse("core:api_update_location", args=[999999]),
                data=json.dumps({"latitude": 12.97, "longitude": 77.59}),
                content_type="application/json",
            ).status_code,
            404,
        )

    @override_settings(GOOGLE_MAPS_API_KEY="", GOOGLE_MAPS_BROWSER_API_KEY="")
    def test_directions_url_encodes_missing_pin_address_and_hides_empty_map(self):
        client = Client()
        client.force_login(self.indiv)
        resp = client.get(reverse("core:request_directions", args=[self.req.pk]))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("destination=Gate%202%2C%20Main%20Road", body)
        self.assertNotIn('id="directions-map"', body)
        self.assertIn("GOOGLE_MAPS_API_KEY", body)

    def test_individual_tracking_otp_notifications_and_history(self):
        client = Client()
        client.force_login(self.indiv)
        # On the way + tracking status for Individual
        client.post(reverse("core:mark_on_the_way", args=[self.req.pk]), {"eta_minutes": "10"})
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, RequestStatus.ON_THE_WAY)
        self.assertTrue(Notification.objects.filter(user=self.hotel, kind="on_the_way").exists())

        # Hotel enters wrong OTP then right OTP
        hotel_client = Client()
        hotel_client.force_login(self.hotel)
        code = derive_code(self.req.pk, self.req.handover.salt)
        wrong = "000000" if code != "000000" else "111111"
        hotel_client.post(reverse("core:confirm_handover", args=[self.req.pk]), {"code": wrong})
        self.req.refresh_from_db()
        self.assertEqual(self.req.handover.failed_attempts, 1)

        hotel_client.post(reverse("core:confirm_handover", args=[self.req.pk]), {"code": code})
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, RequestStatus.COLLECTED)

        # History shows collected pickup for both Hotel and Individual
        hist_ind = client.get(reverse("core:my_requests") + "?view=history")
        self.assertEqual(hist_ind.context["history_count"], 1)
        hist_hotel = hotel_client.get(reverse("core:hotel_history") + "?show=completed")
        self.assertEqual(len(hist_hotel.context["rows"]), 1)
