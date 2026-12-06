"""Aggregate queries for the admin reports page and CSV export — nothing here is
hard-coded; every number comes from the database at request time."""
import csv

from django.db.models import Count, Sum
from django.db.models.functions import TruncMonth
from django.http import HttpResponse
from django.utils import timezone

from core.models import FoodItem, FoodListing, ListingStatus, PickupRecord, PickupRequest, RequestStatus


def summary():
    """The headline numbers the report promises: listings created, donations collected, servings redistributed,
    allocated vs remaining servings, and conversations count."""
    now = timezone.now()
    pickups = PickupRecord.objects.all()
    total_posted = FoodListing.objects.aggregate(total=Sum("total_servings"))["total"] or 0
    total_avail = (
        FoodListing.objects.filter(status=ListingStatus.POSTED, safe_until__gt=now)
        .aggregate(avail=Sum("servings_available"))["avail"]
        or 0
    )
    total_allocated = int(FoodItem.objects.aggregate(total=Sum("allocated_quantity"))["total"] or 0)

    from core.models import Conversation
    total_convs = Conversation.objects.count()

    return {
        "listings_created": FoodListing.objects.count(),
        "listings_live": FoodListing.objects.filter(status=ListingStatus.POSTED, safe_until__gt=now, servings_available__gt=0).count(),
        "listings_expired": FoodListing.objects.filter(status=ListingStatus.EXPIRED).count(),
        "donations_collected": pickups.count(),
        "servings_redistributed": pickups.aggregate(total=Sum("picked_up_servings"))["total"] or 0,
        "servings_posted": total_posted,
        "servings_allocated": total_allocated,
        "servings_remaining": total_avail,
        "total_conversations": total_convs,
        "requests_total": PickupRequest.objects.count(),
        "requests_open": PickupRequest.objects.filter(status__in=RequestStatus.active()).count(),
    }


def monthly_summary():
    """One row per month: listings created, pickups collected and servings redistributed."""
    rows = {}
    for row in FoodListing.objects.annotate(month=TruncMonth("created_at")).values("month").annotate(n=Count("id")):
        rows.setdefault(row["month"], {"month": row["month"], "listings": 0, "pickups": 0, "servings": 0})["listings"] = row["n"]
    collected = (
        PickupRecord.objects
        .annotate(month=TruncMonth("confirmed_at"))
        .values("month")
        .annotate(servings=Sum("picked_up_servings"), pickups=Count("id"))
    )
    for row in collected:
        entry = rows.setdefault(row["month"], {"month": row["month"], "listings": 0, "pickups": 0, "servings": 0})
        entry["pickups"] = row["pickups"]
        entry["servings"] = row["servings"]
    return sorted(rows.values(), key=lambda r: r["month"])


def top_hotels(limit=10):
    return (
        PickupRecord.objects
        .values("donation__hotel__name")
        .annotate(servings=Sum("picked_up_servings"), pickups=Count("id"))
        .order_by("-servings")[:limit]
    )


def top_recipients(limit=10):
    """NGOs and individuals together, by servings collected."""
    totals = {}
    for p in PickupRecord.objects.select_related("ngo", "individual"):
        kind = "NGO" if p.ngo_id else "Individual"
        name = p.ngo.name if p.ngo_id else p.individual.name
        key = (kind, name)
        entry = totals.setdefault(key, {"name": name, "kind": kind, "servings": 0, "pickups": 0})
        entry["servings"] += p.picked_up_servings
        entry["pickups"] += 1
    return sorted(totals.values(), key=lambda e: -e["servings"])[:limit]


def donations_csv():
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="foodbridge_donations.csv"'
    writer = csv.writer(response)
    writer.writerow(["Pickup ID", "Food", "Hotel", "Recipient", "Recipient type", "Servings", "Requested at", "Collected at"])
    rows = (
        PickupRecord.objects
        .select_related("donation__hotel", "pickup_request", "ngo", "individual")
        .prefetch_related("donation__items")
    )
    for p in rows:
        req = p.pickup_request
        writer.writerow(
            [req.pk, p.donation.display_title, p.donation.hotel.name, req.recipient_name, req.recipient_kind, p.picked_up_servings, req.requested_at, p.confirmed_at]
        )
    return response
