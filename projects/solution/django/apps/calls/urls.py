"""Calls routes. Mounted by a deployment's urlconf only when calls are switched on there."""
from django.urls import path

from .api import (
    CallAccessView, CallDetailView, CallListView, JoinView, PersonCallsView, RoomCloseView, RoomCollectionView, RoomEnterView, RoomReleaseSeatView,
    RoomSeatsView, SeatAddToPeopleView, SeatLinkView, SeatUnlinkView, WebhookView,
)

scope = "apix/crm/tenants/<uuid:tenant_id>/projects/<uuid:project_id>/calls/"
room = scope + "rooms/<uuid:room_id>/"
urlpatterns = [
    path(scope + "access/", CallAccessView.as_view(), name="crm-calls-access"),
    path(scope + "rooms/", RoomCollectionView.as_view(), name="crm-calls-rooms"),
    path(scope + "list/", CallListView.as_view(), name="crm-calls-list"),
    path(room, CallDetailView.as_view(), name="crm-calls-room"),
    path(room + "enter/", RoomEnterView.as_view(), name="crm-calls-room-enter"),
    path(room + "release-seat/", RoomReleaseSeatView.as_view(), name="crm-calls-room-release-seat"),
    path(room + "close/", RoomCloseView.as_view(), name="crm-calls-room-close"),
    path(room + "seats/", RoomSeatsView.as_view(), name="crm-calls-room-seats"),
    path(room + "seats/<uuid:seat_id>/link/", SeatLinkView.as_view(), name="crm-calls-seat-link"),
    path(room + "seats/<uuid:seat_id>/unlink/", SeatUnlinkView.as_view(), name="crm-calls-seat-unlink"),
    path(room + "seats/<uuid:seat_id>/add-to-people/", SeatAddToPeopleView.as_view(), name="crm-calls-seat-add"),
    path(scope + "people/<uuid:contact_id>/", PersonCallsView.as_view(), name="crm-calls-person"),
    path("calls/join/<str:slug>/", JoinView.as_view(), name="crm-calls-join"),
    # Internal only: the stack's LiveKit posts here over its own network; nothing public routes to it.
    path("apix/crm/calls/webhook/livekit/", WebhookView.as_view(), name="crm-calls-webhook"),
]
