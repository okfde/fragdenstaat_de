from django.urls import path, re_path
from django.utils.translation import pgettext_lazy
from django.views.decorators.clickjacking import xframe_options_exempt

from .views import (
    DonationCompleteView,
    DonationEmbedView,
    DonationFailedView,
    DonationView,
    DonorChangeEmailView,
    DonorChangeView,
    DonorDonationActionView,
    DonorView,
    create_donation_campaign,
    donation_campaigns,
    donor_confirm_email,
    donor_login,
    donor_logout,
    edit_donation_campaign,
    get_legacy_redirect,
    make_order,
    publish_donation_campaign,
    send_donor_login_link,
    show_donation_campaign,
    upgrade_recurrence,
)

app_name = "fds_donation"

urlpatterns = [
    path("order/<slug:category>/", make_order, name="make_order"),
    path("recurrence/upgrade/", upgrade_recurrence, name="upgrade_recurrence"),
    path(
        pgettext_lazy("url pattern", "donate/"), DonationView.as_view(), name="donate"
    ),
    path(
        pgettext_lazy("url pattern", "donate/embed/"),
        xframe_options_exempt(DonationEmbedView.as_view()),
        name="donate-embed",
    ),
    path(
        pgettext_lazy("url pattern", "donate/complete/"),
        DonationCompleteView.as_view(),
        name="donate-complete",
    ),
    path(
        pgettext_lazy("url pattern", "donate/failed/"),
        DonationFailedView.as_view(),
        name="donate-failed",
    ),
    path(
        pgettext_lazy("url pattern", "your-donation/"),
        DonorView.as_view(),
        name="donor",
    ),
    path(
        pgettext_lazy("url pattern", "send-link/"),
        send_donor_login_link,
        name="donor-send-login-link",
    ),
    path(
        pgettext_lazy("url pattern", "logout/"),
        donor_logout,
        name="donor-logout",
    ),
    re_path(
        pgettext_lazy(
            "url pattern",
            r"^go/(?P<donor_id>\d+)/(?P<token>[^/]+)(?P<next_path>/.*)$",
        ),
        donor_login,
        name="donor-login",
    ),
    re_path(
        pgettext_lazy(
            "url pattern",
            r"^email/(?P<donor_id>\d+)/(?P<token>[^/]+)/$",
        ),
        donor_confirm_email,
        name="donor-confirm_email",
    ),
    re_path(
        pgettext_lazy(
            "url pattern",
            r"^your-donation/(?P<token>[0-9a-z]{8}-[0-9a-z]{4}-"
            "[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{12})/$",
        ),
        get_legacy_redirect("fds_donation:donor"),
        name="donor-legacy",
    ),
    path(
        pgettext_lazy("url pattern", "your-donation/change/"),
        DonorChangeView.as_view(),
        name="donor-change",
    ),
    path(
        pgettext_lazy("url pattern", "your-donation/change-email/"),
        DonorChangeEmailView.as_view(),
        name="donor-change_email",
    ),
    re_path(
        pgettext_lazy(
            "url pattern",
            r"^your-donation/(?P<token>[0-9a-z]{8}-[0-9a-z]{4}-"
            r"[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{12})/change/$",
        ),
        get_legacy_redirect("fds_donation:donor-change"),
        name="donor-legacy-change",
    ),
    path(
        pgettext_lazy("url pattern", "your-donation/donate/"),
        DonorDonationActionView.as_view(),
        name="donor-donate",
    ),
    re_path(
        pgettext_lazy(
            "url pattern",
            r"^your-donation/(?P<token>[0-9a-z]{8}-[0-9a-z]{4}-"
            r"[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{12})/donate/$",
        ),
        get_legacy_redirect("fds_donation:donor-donate"),
        name="donor-legacy-donate",
    ),
    path(
        pgettext_lazy("url pattern", "campaign/"),
        donation_campaigns,
        name="campaigns",
    ),
    path(
        pgettext_lazy("url pattern", "campaign/create/"),
        create_donation_campaign,
        name="campaign-create",
    ),
    path(
        pgettext_lazy("url pattern", "campaign/edit/<slug:slug>-<slug:token>/"),
        edit_donation_campaign,
        name="campaign-edit",
    ),
    path(
        pgettext_lazy("url pattern", "campaign/publish/<slug:slug>-<slug:token>/"),
        publish_donation_campaign,
        name="campaign-publish",
    ),
    path(
        pgettext_lazy("url pattern", "campaign/<slug:slug>-<slug:token>/"),
        show_donation_campaign,
        name="campaign",
    ),
]
