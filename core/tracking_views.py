"""Views and API endpoints for Google Maps Directions, Location Management, and Live GPS Tracking."""
import json
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST, require_GET

from accounts.decorators import hotel_required, recipient_required
from core.exceptions import FoodBridgeError
from core.models import PickupRequest, RequestStatus, TrackingSessionStatus
from core.requests_service import transition_request_status
from core.tracking_service import (
    start_tracking_session,
    update_tracking_location,
    stop_tracking_session,
)
from core.validators import parse_and_validate_coordinates


# ----------------------------------------------------------------------------- Hotel & NGO Location Management
@hotel_required
def hotel_location_manage(request):
    """Allows hotels to search address with Places Autocomplete, geolocate, drag pin, and save pickup coordinates."""
    profile = request.user.profile
    if request.method == "POST":
        address = request.POST.get("address", "").strip()
        city = request.POST.get("city", "").strip()
        state = request.POST.get("state", "").strip()
        postal_code = request.POST.get("postal_code", "").strip()
        google_place_id = request.POST.get("google_place_id", "").strip()
        lat_raw = request.POST.get("latitude", "").strip()
        lng_raw = request.POST.get("longitude", "").strip()

        if not address:
            messages.error(request, "Please enter a valid pickup address.")
            return redirect("core:hotel_location_manage")

        try:
            lat, lng = parse_and_validate_coordinates(lat_raw, lng_raw, required=False)
        except ValidationError as exc:
            messages.error(request, exc.message)
            return redirect("core:hotel_location_manage")

        profile.address = address
        profile.city = city
        profile.state = state
        profile.postal_code = postal_code
        profile.google_place_id = google_place_id
        profile.latitude = lat
        profile.longitude = lng
        profile.location_updated_at = timezone.now()
        profile.save(update_fields=[
            "address", "city", "state", "postal_code", "google_place_id",
            "latitude", "longitude", "location_updated_at"
        ])

        messages.success(request, "Pickup location confirmed and saved.")
        return redirect("core:hotel_dashboard")

    return render(request, "core/hotel_location_manage.html", {
        "profile": profile,
        "GOOGLE_MAPS_BROWSER_API_KEY": settings.GOOGLE_MAPS_API_KEY,
    })


@recipient_required
def ngo_location_manage(request):
    """Allows NGOs and individual recipients to view, set, or confirm their destination location pin."""
    profile = request.user.profile
    if request.method == "POST":
        address = request.POST.get("address", "").strip()
        service_area = request.POST.get("service_area", "").strip()
        lat_raw = request.POST.get("latitude", "").strip()
        lng_raw = request.POST.get("longitude", "").strip()

        if not address:
            messages.error(request, "Please enter a valid destination address.")
            return redirect("core:ngo_location_manage")

        try:
            lat, lng = parse_and_validate_coordinates(lat_raw, lng_raw, required=False)
        except ValidationError as exc:
            messages.error(request, exc.message)
            return redirect("core:ngo_location_manage")

        profile.address = address
        profile.latitude = lat
        profile.longitude = lng
        update_fields = ["address", "latitude", "longitude"]
        if request.user.is_ngo and service_area:
            profile.service_area = service_area[:200]
            update_fields.append("service_area")
        profile.save(update_fields=update_fields)

        messages.success(request, "Destination location confirmed and saved.")
        return redirect("core:ngo_dashboard")

    return render(request, "core/ngo_location_manage.html", {
        "profile": profile,
    })


# ----------------------------------------------------------------------------- Directions & Live Journey (Recipient)
@recipient_required
def request_directions(request, pk):
    """View directions for an approved pickup request (NGO or Individual)."""
    user = request.user
    req = get_object_or_404(
        PickupRequest.objects.select_related("listing__hotel", "ngo", "individual").prefetch_related("status_history__actor"),
        pk=pk,
    )
    is_owner = (
        (req.ngo and req.ngo.user == user)
        or (req.individual and req.individual.user == user)
    )
    if not is_owner:
        raise PermissionDenied("You do not own this pickup request.")

    eligible = (
        RequestStatus.CONFIRMED,
        RequestStatus.PARTIALLY_APPROVED,
        RequestStatus.PICKUP_SCHEDULED,
        RequestStatus.PICKED_UP,
        RequestStatus.ON_THE_WAY,
        RequestStatus.IN_TRANSIT,
        RequestStatus.COLLECTED,
        RequestStatus.DELIVERED,
    )
    if req.status not in eligible:
        messages.warning(request, "Directions are only available once the hotel confirms your request.")
        return redirect("core:my_requests")

    active_session = req.tracking_sessions.filter(
        status__in=[
            TrackingSessionStatus.WAITING,
            TrackingSessionStatus.AWAITING_PERMISSION,
            TrackingSessionStatus.ACTIVE,
            TrackingSessionStatus.LOCATION_UNAVAILABLE,
            TrackingSessionStatus.DELAYED,
            TrackingSessionStatus.ARRIVING_SOON,
            TrackingSessionStatus.ARRIVED,
        ]
    ).first()

    hotel = req.listing.hotel
    recipient = req.recipient
    destination_str = f"{hotel.latitude},{hotel.longitude}" if hotel.has_pin else req.listing.location_text

    return render(request, "core/request_directions.html", {
        "pickup_request": req,
        "listing": req.listing,
        "hotel": hotel,
        "recipient": recipient,
        "active_session": active_session,
        "destination_str": destination_str,
        "timeline": req.status_history.select_related("actor").order_by("created_at", "id"),
        "GOOGLE_MAPS_BROWSER_API_KEY": settings.GOOGLE_MAPS_API_KEY,
    })


# ----------------------------------------------------------------------------- Status Updates & Tracking AJAX Endpoints
def _serialize_timeline(req):
    entries = req.status_history.select_related("actor").order_by("created_at", "id")
    labels = dict(RequestStatus.choices)
    out = []
    for entry in entries:
        out.append({
            "id": entry.pk,
            "old_status": entry.old_status,
            "old_status_display": labels.get(entry.old_status, entry.old_status),
            "new_status": entry.new_status,
            "new_status_display": labels.get(entry.new_status, entry.new_status),
            "actor": entry.actor.display_name if entry.actor else "System",
            "note": entry.note,
            "latitude": entry.latitude,
            "longitude": entry.longitude,
            "timestamp": entry.created_at.isoformat(),
            "timestamp_human": timezone.localtime(entry.created_at).strftime("%d %b, %H:%M"),
        })
    return out


@login_required
@require_POST
def request_status_update(request, pk):
    """HTML form POST endpoint for validated status updates (Schedule Pickup, In Transit, Delivered)."""
    new_status = request.POST.get("status", "").strip()
    note = request.POST.get("note", "").strip()
    lat_raw = request.POST.get("latitude", "").strip() or None
    lng_raw = request.POST.get("longitude", "").strip() or None
    eta_raw = request.POST.get("eta_minutes", "").strip() or None
    sched_raw = request.POST.get("scheduled_pickup_at", "").strip() or None

    eta = int(eta_raw) if eta_raw and eta_raw.isdigit() else None
    sched_dt = parse_datetime(sched_raw) if sched_raw else None
    if sched_dt and timezone.is_naive(sched_dt):
        sched_dt = timezone.make_aware(sched_dt)

    try:
        updated = transition_request_status(
            pk,
            new_status,
            request.user,
            note=note,
            latitude=lat_raw,
            longitude=lng_raw,
            eta_minutes=eta,
            scheduled_pickup_at=sched_dt,
        )
        messages.success(request, f"Status updated to {updated.get_status_display()}.")
    except PermissionDenied:
        raise
    except FoodBridgeError as exc:
        messages.error(request, str(exc))

    next_url = request.POST.get("next", "").strip()
    if next_url.startswith("/"):
        return redirect(next_url)
    return redirect("core:hotel_requests" if request.user.is_hotel else "core:my_requests")


@require_POST
def api_update_request_status(request, pk):
    """AJAX endpoint for validated status transitions with optional real device lat/lng."""
    user = request.user
    if not user.is_authenticated:
        return JsonResponse({"error": "Authentication required", "authenticated": False}, status=401)
    try:
        data = json.loads(request.body) if request.body else request.POST
        new_status = (data.get("status") or "").strip()
        note = (data.get("note") or "").strip()
        lat = data.get("latitude")
        lng = data.get("longitude")
        eta = data.get("eta_minutes")
        if eta is not None and str(eta).strip() != "":
            eta = int(eta)
        else:
            eta = None
        updated = transition_request_status(
            pk,
            new_status,
            user,
            note=note,
            latitude=lat,
            longitude=lng,
            eta_minutes=eta,
        )
        return JsonResponse({
            "success": True,
            "status": updated.status,
            "status_display": updated.get_status_display(),
            "step_index": updated.step_index,
            "timeline": _serialize_timeline(updated),
        })
    except PickupRequest.DoesNotExist:
        return JsonResponse({"error": "Pickup request not found."}, status=404)
    except PermissionDenied as e:
        return JsonResponse({"error": str(e)}, status=403)
    except (FoodBridgeError, ValueError, TypeError) as e:
        return JsonResponse({"error": str(e)}, status=400)
@require_POST
def api_start_tracking(request, pk):
    """Start live GPS journey."""
    user = request.user
    if not user.is_authenticated:
        return JsonResponse({"error": "Authentication required", "authenticated": False}, status=401)
    try:
        session = start_tracking_session(pk, user)
        return JsonResponse({
            "success": True,
            "session_id": session.pk,
            "status": session.status,
            "message": "Live journey started.",
        })
    except Http404 as e:
        return JsonResponse({"error": str(e)}, status=404)
    except FoodBridgeError as e:
        return JsonResponse({"error": str(e)}, status=400)
    except PermissionDenied as e:
        return JsonResponse({"error": str(e)}, status=403)


@require_POST
def api_update_location(request, pk):
    """Receive live coordinates from recipient's browser."""
    user = request.user
    if not user.is_authenticated:
        return JsonResponse({"error": "Authentication required", "authenticated": False}, status=401)

    try:
        data = json.loads(request.body) if request.body else request.POST
        lat = data.get("latitude")
        lng = data.get("longitude")
        acc = data.get("accuracy")
        session = update_tracking_location(pk, user, lat, lng, acc)
        return JsonResponse({
            "success": True,
            "session_id": session.pk,
            "status": session.status,
            "distance_meters": session.last_distance_meters,
            "last_updated": session.last_updated.isoformat() if session.last_updated else None,
        })
    except Http404 as e:
        return JsonResponse({"error": str(e)}, status=404)
    except PermissionDenied as e:
        return JsonResponse({"error": str(e)}, status=403)
    except (FoodBridgeError, ValueError, TypeError) as e:
        return JsonResponse({"error": str(e)}, status=400)


@require_POST
def api_stop_tracking(request, pk):
    """Stop live location sharing."""
    user = request.user
    if not user.is_authenticated:
        return JsonResponse({"error": "Authentication required", "authenticated": False}, status=401)

    try:
        stop_tracking_session(pk, user, reason="user_stopped")
        return JsonResponse({"success": True, "message": "Location sharing stopped."})
    except Http404 as e:
        return JsonResponse({"error": str(e)}, status=404)
    except PermissionDenied as e:
        return JsonResponse({"error": str(e)}, status=403)
    except FoodBridgeError as e:
        return JsonResponse({"error": str(e)}, status=400)


@require_GET
def api_tracking_status(request, pk):
    """Polling endpoint returning request status, timeline, and live GPS position if shared."""
    user = request.user
    if not user.is_authenticated:
        return JsonResponse({"error": "Authentication required", "authenticated": False}, status=401)

    req = get_object_or_404(
        PickupRequest.objects.select_related("listing__hotel__user", "ngo", "individual").prefetch_related("status_history__actor"),
        pk=pk,
    )
    # Ensure hotel ownership or recipient ownership
    is_hotel = (req.listing.hotel.user == user)
    is_recipient = (
        (req.ngo and req.ngo.user == user)
        or (req.individual and req.individual.user == user)
    )
    if not (is_hotel or is_recipient or user.is_admin_role):
        return JsonResponse({"error": "Permission denied for this pickup request."}, status=403)

    hotel = req.listing.hotel
    recipient = req.recipient
    timeline = _serialize_timeline(req)
    session = req.tracking_sessions.order_by("-started_at").first()

    base_payload = {
        "request_status": req.status,
        "request_status_display": req.get_status_display(),
        "step_index": req.step_index,
        "eta_minutes": req.eta_minutes,
        "scheduled_pickup_at": req.scheduled_pickup_at.isoformat() if req.scheduled_pickup_at else None,
        "recipient_name": req.recipient_name,
        "hotel_lat": hotel.latitude,
        "hotel_lng": hotel.longitude,
        "hotel_name": hotel.name,
        "recipient_lat": recipient.latitude,
        "recipient_lng": recipient.longitude,
        "timeline": timeline,
    }

    if not session:
        return JsonResponse({
            **base_payload,
            "active": False,
            "has_live_location": False,
            "status": "no_session",
            "status_display": req.get_status_display(),
            "latitude": None,
            "longitude": None,
        })

    has_coords = session.current_latitude is not None and session.current_longitude is not None
    return JsonResponse({
        **base_payload,
        "active": session.is_active,
        "is_stale": session.is_stale,
        "has_live_location": has_coords,
        "status": session.status,
        "status_display": session.get_status_display(),
        "latitude": session.current_latitude if has_coords else None,
        "longitude": session.current_longitude if has_coords else None,
        "accuracy": session.accuracy,
        "distance_meters": session.last_distance_meters,
        "last_updated": session.last_updated.isoformat() if session.last_updated else None,
        "last_updated_human": timezone.localtime(session.last_updated).strftime("%H:%M:%S") if session.last_updated else "Never",
    })
