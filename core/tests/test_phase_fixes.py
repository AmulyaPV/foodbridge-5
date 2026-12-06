"""Tests for Maps/location validation, status tracking transitions,
serving quantity rules, duplicate pickup prevention, concurrency, and dashboard accuracy."""
from decimal import Decimal
import json
import threading
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, OperationalError, connection, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from console import reports
from core.exceptions import FoodBridgeError
from core.handover_service import confirm_handover, derive_code
from core.listings_service import create_listing
from core.models import (
    FoodListing,
    ListingStatus,
    PickupRecord,
    PickupRequest,
    RequestStatus,
    RequestStatusHistory,
)
from core.requests_service import (
    confirm_pickup,
    confirm_request,
    create_request,
    decide_request,
    respond_to_proposal,
    transition_request_status,
)
from core.testing import create_hotel, create_ngo


def _make_listing(hotel, total=100, items=None):
    now = timezone.now()
    if items is None:
        items = [{"name": "Veg Pulao", "category": "veg", "quantity": total, "unit": "servings"}]
    return create_listing(
        hotel=hotel.profile,
        total_servings=total,
        pickup_window_start=now + timezone.timedelta(minutes=5),
        pickup_window_end=now + timezone.timedelta(hours=3),
        safe_until=now + timezone.timedelta(hours=5),
        items_data=items,
        photo_files=[],
    )


class QuantityAndPickupRulesTests(TestCase):
    def setUp(self):
        self.hotel = create_hotel(approved=True)
        self.ngo_a = create_ngo(approved=True, capacity=200)
        self.ngo_b = create_ngo(approved=True, capacity=200)

    def test_worked_example_partial_pickups_and_visibility(self):
        """Total 100 -> NGO A requests 60 & picks up 60 -> remaining 40 -> NGO B 41 rejected -> NGO B 40 -> remaining 0."""
        listing = _make_listing(self.hotel, total=100)

        # 1. NGO A requests 60 -> submitting does NOT reduce available quantity
        req_a = create_request(listing, self.ngo_a.profile, amount=60)
        listing.refresh_from_db()
        self.assertEqual(listing.servings_available, 100)
        self.assertEqual(listing.picked_up_servings, 0)

        # 2. Hotel approves & NGO A picks up 60
        confirm_request(req_a.pk, self.hotel)
        code_a = derive_code(req_a.pk, req_a.handover.salt)
        confirm_handover(req_a.pk, code_a, self.hotel)

        listing.refresh_from_db()
        self.assertEqual(listing.picked_up_servings, 60)
        self.assertEqual(listing.servings_available, 40)
        self.assertEqual(listing.uncollected_servings, 40)
        self.assertEqual(listing.status, ListingStatus.POSTED)
        self.assertEqual(PickupRecord.objects.filter(donation=listing).count(), 1)

        # Donation stays visible on NGO dashboard when remaining > 0
        ngo_b_client = Client()
        ngo_b_client.force_login(self.ngo_b)
        dash = ngo_b_client.get(reverse("core:ngo_dashboard"))
        self.assertIn(listing, dash.context["listings"])

        # 3. NGO B requesting 41 is rejected
        with self.assertRaises(FoodBridgeError):
            create_request(listing, self.ngo_b.profile, amount=41)

        # 4. NGO B requests 40 and picks up 40 -> remaining 0 & hidden
        req_b = create_request(listing, self.ngo_b.profile, amount=40)
        confirm_request(req_b.pk, self.hotel)
        code_b = derive_code(req_b.pk, req_b.handover.salt)
        confirm_handover(req_b.pk, code_b, self.hotel)

        listing.refresh_from_db()
        self.assertEqual(listing.picked_up_servings, 100)
        self.assertEqual(listing.servings_available, 0)
        self.assertEqual(listing.uncollected_servings, 0)
        self.assertEqual(listing.status, ListingStatus.FULFILLED)

        dash_after = ngo_b_client.get(reverse("core:ngo_dashboard"))
        self.assertNotIn(listing, dash_after.context["listings"])

    def test_invalid_requested_servings_rejected(self):
        listing = _make_listing(self.hotel, total=50)
        for bad in (0, -3, 2.5, "abc", None):
            with self.assertRaises(FoodBridgeError):
                create_request(listing, self.ngo_a.profile, amount=bad)

        # HTTP endpoint also rejects 0 and negative
        client = Client()
        client.force_login(self.ngo_a)
        resp = client.post(reverse("core:request_create", args=[listing.pk]), {"amount": "0"}, follow=True)
        self.assertEqual(PickupRequest.objects.count(), 0)
        self.assertContains(resp, "at least 1")

    def test_multiple_pending_requests_revalidated_at_confirmation(self):
        listing = _make_listing(self.hotel, total=100)
        req_a = create_request(listing, self.ngo_a.profile, amount=60)
        req_b = create_request(listing, self.ngo_b.profile, amount=60)

        # Neither pending request reduced availability
        listing.refresh_from_db()
        self.assertEqual(listing.servings_available, 100)

        # Confirm NGO A -> 40 left
        confirm_request(req_a.pk, self.hotel)
        confirm_handover(req_a.pk, derive_code(req_a.pk, req_a.handover.salt), self.hotel)

        # Confirming NGO B for 60 must fail because only 40 remain
        with self.assertRaises(FoodBridgeError):
            confirm_request(req_b.pk, self.hotel)

    def test_duplicate_pickup_confirmation_is_idempotent(self):
        listing = _make_listing(self.hotel, total=50)
        req = create_request(listing, self.ngo_a.profile, amount=20)
        confirm_request(req.pk, self.hotel)

        confirm_pickup(req.pk, self.hotel)
        confirm_pickup(req.pk, self.hotel)  # Duplicate call / double-click

        listing.refresh_from_db()
        self.assertEqual(PickupRecord.objects.filter(pickup_request=req).count(), 1)
        self.assertEqual(listing.picked_up_servings, 20)

    def test_db_check_constraint_blocks_over_picked_up_or_negative_available(self):
        listing = _make_listing(self.hotel, total=10)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FoodListing.objects.filter(pk=listing.pk).update(picked_up_servings=11)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FoodListing.objects.filter(pk=listing.pk).update(servings_available=11)


class ConcurrencyPickupTests(TransactionTestCase):
    def test_competing_confirmations_and_pickups_cannot_overallocate(self):
        hotel = create_hotel(approved=True)
        ngo_a = create_ngo(approved=True, capacity=100)
        ngo_b = create_ngo(approved=True, capacity=100)
        listing = _make_listing(hotel, total=50)

        req_a = create_request(listing, ngo_a.profile, amount=40)
        req_b = create_request(listing, ngo_b.profile, amount=40)

        # Competing confirmations: first wins, second is rejected without over-allocation
        confirm_request(req_a.pk, hotel)
        with self.assertRaises(FoodBridgeError):
            confirm_request(req_b.pk, hotel)

        # Threaded contention check (with SQLite lock handling)
        errors = []
        successes = []

        def worker(req_id):
            try:
                confirm_pickup(req_id, hotel)
                successes.append(req_id)
            except (FoodBridgeError, OperationalError) as exc:
                errors.append(str(exc))
            finally:
                connection.close()

        t1 = threading.Thread(target=worker, args=(req_a.pk,))
        t2 = threading.Thread(target=worker, args=(req_b.pk,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        listing.refresh_from_db()
        self.assertLessEqual(len(successes), 1)
        self.assertEqual(listing.servings_available, 10)
        self.assertLessEqual(listing.picked_up_servings, 40)


class StatusTrackingAndPermissionsTests(TestCase):
    def setUp(self):
        self.hotel = create_hotel(approved=True)
        self.other_hotel = create_hotel(approved=True)
        self.ngo = create_ngo(approved=True, capacity=100)
        self.other_ngo = create_ngo(approved=True, capacity=100)
        self.listing = _make_listing(self.hotel, total=40)
        self.req = create_request(self.listing, self.ngo.profile, amount=15)

    def test_full_status_flow_creates_tracking_records_with_real_or_null_coords(self):
        # Requested -> Confirmed -> Pickup Scheduled -> Picked Up -> In Transit -> Delivered
        transition_request_status(self.req.pk, RequestStatus.CONFIRMED, self.hotel, note="Accepted")
        transition_request_status(
            self.req.pk,
            RequestStatus.PICKUP_SCHEDULED,
            self.ngo,
            note="Scheduled 5 PM",
            latitude=12.9718,
            longitude=77.5949,
        )
        transition_request_status(self.req.pk, RequestStatus.PICKED_UP, self.hotel, note="Picked up at gate")
        transition_request_status(
            self.req.pk,
            RequestStatus.IN_TRANSIT,
            self.ngo,
            note="On highway",
            latitude=12.9750,
            longitude=77.6000,
        )
        transition_request_status(self.req.pk, RequestStatus.DELIVERED, self.ngo, note="Delivered to shelter")

        self.req.refresh_from_db()
        self.assertEqual(self.req.status, RequestStatus.DELIVERED)
        history = list(RequestStatusHistory.objects.filter(pickup_request=self.req).order_by("created_at", "id"))
        statuses = [h.new_status for h in history]
        self.assertEqual(
            statuses,
            [
                RequestStatus.REQUESTED,
                RequestStatus.CONFIRMED,
                RequestStatus.PICKUP_SCHEDULED,
                RequestStatus.PICKED_UP,
                RequestStatus.IN_TRANSIT,
                RequestStatus.DELIVERED,
            ],
        )
        # Coordinates are only stored when provided, never invented
        self.assertIsNone(history[1].latitude)
        self.assertEqual(history[2].latitude, 12.9718)
        self.assertIsNone(history[3].latitude)
        self.assertEqual(history[4].latitude, 12.9750)
        self.assertIsNone(history[5].latitude)

    def test_invalid_status_transitions_rejected(self):
        with self.assertRaises(FoodBridgeError):
            transition_request_status(self.req.pk, RequestStatus.DELIVERED, self.ngo)
        with self.assertRaises(FoodBridgeError):
            transition_request_status(self.req.pk, RequestStatus.PICKED_UP, self.hotel)

    def test_permissions_enforced_for_status_updates_and_polling(self):
        # Other hotel / other NGO blocked
        with self.assertRaises(PermissionDenied):
            transition_request_status(self.req.pk, RequestStatus.CONFIRMED, self.other_hotel)
        with self.assertRaises(PermissionDenied):
            transition_request_status(self.req.pk, RequestStatus.CONFIRMED, self.ngo)

        confirm_request(self.req.pk, self.hotel)

        # HTTP polling permissions
        other_client = Client()
        other_client.force_login(self.other_ngo)
        self.assertEqual(other_client.get(reverse("core:api_tracking_status", args=[self.req.pk])).status_code, 403)

        ngo_client = Client()
        ngo_client.force_login(self.ngo)
        res = ngo_client.get(reverse("core:api_tracking_status", args=[self.req.pk]))
        self.assertEqual(res.status_code, 200)
        payload = res.json()
        self.assertFalse(payload["has_live_location"])
        self.assertIsNone(payload["latitude"])
        self.assertGreaterEqual(len(payload["timeline"]), 2)


class LocationAndDashboardAccuracyTests(TestCase):
    def setUp(self):
        self.hotel = create_hotel(approved=True)
        self.ngo = create_ngo(approved=True, capacity=100)

    def test_ngo_location_manage_saves_and_validates_coordinates(self):
        client = Client()
        client.force_login(self.ngo)
        self.assertEqual(client.get(reverse("core:ngo_location_manage")).status_code, 200)

        # Out-of-range latitude rejected
        client.post(
            reverse("core:ngo_location_manage"),
            {"address": "Test Rd", "latitude": "120.5", "longitude": "77.5"},
        )
        self.ngo.profile.refresh_from_db()
        self.assertNotEqual(self.ngo.profile.latitude, 120.5)

        # Partial coordinates rejected
        client.post(
            reverse("core:ngo_location_manage"),
            {"address": "Test Rd", "latitude": "12.95", "longitude": ""},
        )
        self.ngo.profile.refresh_from_db()
        self.assertNotEqual(self.ngo.profile.latitude, 12.95)

        # Valid coordinates saved
        resp = client.post(
            reverse("core:ngo_location_manage"),
            {"address": "12 Richmond Rd", "service_area": "Central", "latitude": "12.9650", "longitude": "77.6010"},
        )
        self.assertRedirects(resp, reverse("core:ngo_dashboard"))
        self.ngo.profile.refresh_from_db()
        self.assertEqual(self.ngo.profile.latitude, 12.9650)
        self.assertEqual(self.ngo.profile.longitude, 77.6010)

    @override_settings(GOOGLE_MAPS_API_KEY="", GOOGLE_MAPS_BROWSER_API_KEY="")
    def test_missing_maps_key_renders_friendly_fallback(self):
        hotel_client = Client()
        hotel_client.force_login(self.hotel)
        resp = hotel_client.get(reverse("core:hotel_location_manage"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "GOOGLE_MAPS_API_KEY")

        ngo_client = Client()
        ngo_client.force_login(self.ngo)
        resp_ngo = ngo_client.get(reverse("core:ngo_location_manage"))
        self.assertEqual(resp_ngo.status_code, 200)
        self.assertContains(resp_ngo, "GOOGLE_MAPS_API_KEY")

    def test_dashboard_accuracy_after_partial_approval_and_pickup(self):
        listing = _make_listing(self.hotel, total=100)
        item = listing.items.first()
        # NGO requests 50, hotel proposes 20, NGO accepts 20, and picks up 20
        req = create_request(listing, self.ngo.profile, item_quantities={item.id: 50})
        req_item = req.items.first()
        decide_request(
            req.pk,
            self.hotel,
            action="partial_decide",
            item_decisions={req_item.id: {"action": "propose", "quantity": 20}},
        )
        respond_to_proposal(req.pk, self.ngo, accept=True)
        confirm_handover(req.pk, derive_code(req.pk, req.handover.salt), self.hotel)

        hotel_client = Client()
        hotel_client.force_login(self.hotel)
        dash = hotel_client.get(reverse("core:hotel_dashboard"))
        self.assertEqual(dash.context["collected_servings"], 20)
        self.assertEqual(dash.context["servings_on_offer"], 80)
        self.assertEqual(dash.context["total_donated_servings"], 100)

        ngo_client = Client()
        ngo_client.force_login(self.ngo)
        my_req = ngo_client.get(reverse("core:my_requests"))
        self.assertEqual(my_req.context["collected_servings"], 20)

        rep = reports.summary()
        self.assertEqual(rep["servings_redistributed"], 20)
        self.assertEqual(rep["servings_allocated"], 20)
        self.assertEqual(rep["servings_remaining"], 80)

    def test_role_aware_landing_links_and_request_chat_route(self):
        listing = _make_listing(self.hotel, total=50)
        req = create_request(listing, self.ngo.profile, amount=10)

        hotel_client = Client()
        hotel_client.force_login(self.hotel)
        landing_resp = hotel_client.get(reverse("core:landing"))
        self.assertEqual(landing_resp.status_code, 200)
        self.assertContains(landing_resp, reverse("core:hotel_dashboard"))
        self.assertNotContains(landing_resp, "View all in food feed")

        chat_resp = hotel_client.get(reverse("core:request_chat", args=[req.pk]))
        self.assertEqual(chat_resp.status_code, 302)
        self.assertIn("/messages/", chat_resp.url)

        stranger = create_ngo(approved=True)
        stranger_client = Client()
        stranger_client.force_login(stranger)
        self.assertEqual(stranger_client.get(reverse("core:request_chat", args=[req.pk])).status_code, 403)
        # 403 page links to dashboard for authenticated users
        forbidden = hotel_client.get(reverse("core:ngo_dashboard"))
        self.assertEqual(forbidden.status_code, 403)
        self.assertContains(forbidden, reverse("accounts:home"), status_code=403)

    def test_quick_confirm_and_decide_views_two_items(self):
        """Covers Quick Confirm All, Approve All As Requested, and Submit Decision (exact quantities)."""
        # 1. Quick Confirm All (/hotel/requests/<pk>/confirm/)
        listing1 = _make_listing(
            self.hotel,
            total=50,
            items=[
                {"name": "veg biriyani", "category": "veg", "quantity": 40, "unit": "servings"},
                {"name": "puri", "category": "veg", "quantity": 10, "unit": "servings"},
            ],
        )
        i1, i2 = list(listing1.items.order_by("id"))
        req1 = create_request(listing1, self.ngo.profile, item_quantities={i1.id: 20, i2.id: 5})

        hotel_client = Client()
        hotel_client.force_login(self.hotel)
        r_confirm = hotel_client.post(reverse("core:request_confirm", args=[req1.pk]))
        self.assertEqual(r_confirm.status_code, 302)
        req1.refresh_from_db()
        self.assertEqual(req1.status, RequestStatus.CONFIRMED)
        self.assertTrue(hasattr(req1, "handover"))
        i1.refresh_from_db()
        i2.refresh_from_db()
        self.assertEqual(i1.remaining_quantity, Decimal("20"))
        self.assertEqual(i2.remaining_quantity, Decimal("5"))

        # 2. Approve All As Requested (/hotel/requests/<pk>/decide/ action=approve_all)
        req2 = create_request(listing1, create_ngo(approved=True).profile, item_quantities={i1.id: 10, i2.id: 5})
        r_approve_all = hotel_client.post(
            reverse("core:hotel_decide_request", args=[req2.pk]),
            {"action": "approve_all"},
        )
        self.assertEqual(r_approve_all.status_code, 302)
        req2.refresh_from_db()
        self.assertEqual(req2.status, RequestStatus.CONFIRMED)
        self.assertTrue(hasattr(req2, "handover"))

        # 3. Submit Decision with exact requested decimal strings (/hotel/requests/<pk>/decide/)
        req3 = create_request(listing1, create_ngo(approved=True).profile, item_quantities={i1.id: 10})
        ri3 = req3.items.first()
        r_submit = hotel_client.post(
            reverse("core:hotel_decide_request", args=[req3.pk]),
            {
                "action": "partial_decide",
                f"item_action_{ri3.id}": "approve",
                f"item_qty_{ri3.id}": "10.00",
            },
        )
        self.assertEqual(r_submit.status_code, 302)
        req3.refresh_from_db()
        self.assertEqual(req3.status, RequestStatus.CONFIRMED)

    def test_select_for_update_with_nullable_relations_uses_of_self(self):
        """PostgreSQL rejects FOR UPDATE on LEFT OUTER JOIN unless of=('self',) is specified."""
        from pathlib import Path
        import re

        qs = (
            PickupRequest.objects.select_for_update(of=("self",))
            .select_related("listing__hotel__user", "ngo__user", "individual__user")
        )
        self.assertEqual(qs.query.select_for_update_of, ("self",))

        service_dir = Path(__file__).resolve().parent.parent
        bad_calls = []
        pattern = re.compile(r"\.select_for_update\(\s*\)\s*\.select_related\([^)]*(?:ngo__|individual__|handover)")
        for path in service_dir.glob("*_service.py"):
            text = path.read_text(encoding="utf-8")
            if pattern.search(text):
                bad_calls.append(path.name)
        self.assertEqual(bad_calls, [])
