from django.urls import path

from . import views
from . import tracking_views

app_name = "core"

urlpatterns = [
    path("", views.landing, name="landing"),

    # Hotel
    path("hotel/listings/", views.hotel_dashboard, name="hotel_dashboard"),
    path("hotel/listings/new/", views.listing_create, name="listing_create"),
    path("hotel/listings/<int:pk>/edit/", views.listing_edit, name="listing_edit"),
    path("hotel/listings/<int:pk>/cancel/", views.listing_cancel, name="listing_cancel"),
    path("hotel/listings/<int:pk>/repost/", views.listing_repost, name="listing_repost"),
    path("hotel/requests/", views.hotel_requests, name="hotel_requests"),
    path("hotel/requests/<int:pk>/confirm/", views.request_confirm, name="request_confirm"),
    path("hotel/requests/<int:pk>/reject/", views.request_reject, name="request_reject"),
    path("hotel/requests/<int:pk>/handover/", views.confirm_handover, name="confirm_handover"),
    path("hotel/history/", views.hotel_history, name="hotel_history"),
    path("hotel/impact-certificate/", views.impact_certificate, name="impact_certificate"),

    # NGO
    path("food/", views.ngo_dashboard, name="ngo_dashboard"),
    path("food/<int:pk>/", views.listing_detail, name="listing_detail"),
    path("food/<int:pk>/request/", views.request_create, name="request_create"),
    path("food/<int:pk>/report/", views.listing_report, name="listing_report"),
    path("ngo/requests/", views.my_requests, name="my_requests"),
    path("ngo/requests/<int:pk>/on-the-way/", views.mark_on_the_way, name="mark_on_the_way"),
    path("ngo/requests/<int:pk>/code/regenerate/", views.code_regenerate, name="code_regenerate"),

    # Shared
    path("requests/<int:pk>/cancel/", views.request_cancel, name="request_cancel"),
    path("needs/", views.needs_board, name="needs_board"),
    path("needs/<int:pk>/close/", views.need_close, name="need_close"),
    path("notifications/", views.notifications, name="notifications"),

    # Messaging & Partial Decisions
    path("messages/", views.conversation_list, name="conversation_list"),
    path("messages/<int:pk>/", views.conversation_detail, name="conversation_detail"),
    path("messages/<int:pk>/send/", views.api_send_message, name="api_send_message"),
    path("messages/<int:pk>/poll/", views.api_poll_messages, name="api_poll_messages"),
    path("food/<int:pk>/contact/", views.contact_hotel_for_listing, name="contact_hotel_for_listing"),
    path("requests/<int:pk>/chat/", views.request_chat, name="request_chat"),
    path("requests/<int:pk>/propose-time/", views.propose_pickup_time, name="propose_pickup_time"),
    path("hotel/requests/<int:pk>/decide/", views.hotel_decide_request, name="hotel_decide_request"),
    path("ngo/requests/<int:pk>/proposal/", views.recipient_review_proposal, name="recipient_review_proposal"),

    # Directions, Location Management & Live GPS Tracking
    path("hotel/location/", tracking_views.hotel_location_manage, name="hotel_location_manage"),
    path("ngo/location/", tracking_views.ngo_location_manage, name="ngo_location_manage"),
    path("requests/<int:pk>/directions/", tracking_views.request_directions, name="request_directions"),
    path("requests/<int:pk>/status/", tracking_views.request_status_update, name="request_status_update"),
    path("api/requests/<int:pk>/status/", tracking_views.api_update_request_status, name="api_update_request_status"),
    path("api/requests/<int:pk>/tracking/start/", tracking_views.api_start_tracking, name="api_start_tracking"),
    path("api/requests/<int:pk>/tracking/location/", tracking_views.api_update_location, name="api_update_location"),
    path("api/requests/<int:pk>/tracking/stop/", tracking_views.api_stop_tracking, name="api_stop_tracking"),
    path("api/requests/<int:pk>/tracking/status/", tracking_views.api_tracking_status, name="api_tracking_status"),
]
