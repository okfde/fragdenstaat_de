from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import DisallowedHost
from django.http import HttpResponse
from django.shortcuts import Http404, get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from froide.helper.utils import get_redirect, is_ajax

from .forms import NewsletterForm, NewslettersUserForm, UnsubscribeFeedbackForm
from .models import Newsletter, Segment, Subscriber, UnsubscribeFeedback
from .utils import SubscriptionResult, subscribed_newsletters


def is_accessing_user_allowed(request):
    request_origin = request.META.get("HTTP_ORIGIN")
    if not request_origin:
        return False
    try:
        good_host = request.get_host()
    except DisallowedHost:
        pass
    else:
        good_origin = "%s://%s" % (
            "https" if request.is_secure() else "http",
            good_host,
        )
        if request_origin == good_origin:
            return True

    return False


@require_POST
@csrf_exempt
def newsletter_ajax_subscribe_request(request, newsletter_slug=None):
    if not is_ajax(request):
        raise Http404

    include_user = is_accessing_user_allowed(request)
    user = None
    if include_user and request.user.is_authenticated:
        user = request.user

    newsletter = get_object_or_404(
        Newsletter, slug=newsletter_slug or settings.DEFAULT_NEWSLETTER
    )

    form = NewsletterForm(
        data=request.POST,
        request=request,
    )
    if form.is_valid():
        result, subscriber = form.save(newsletter, user)

        if result == SubscriptionResult.ALREADY_SUBSCRIBED:
            msg = _("You are already subscribed to our newsletter.")
            return HttpResponse(
                content=f"""<div class="alert alert-info" role="alert">
            {msg}
            </div>""".encode("utf-8")
            )
        elif result == SubscriptionResult.SUBSCRIBED:
            msg = _("You have been subscribed to our newsletter.")
            return HttpResponse(
                content=f"""<div class="alert alert-primary" role="alert">
            {msg}
            </div>""".encode("utf-8")
            )

        msg = _("You have received an email to confirm your subscription.")
        return HttpResponse(
            content=f"""<div class="alert alert-primary" role="alert">
        {msg}
        </div>""".encode("utf-8")
        )
    url = "{}?{}".format(
        reverse(
            "newsletter_subscribe_request",
            kwargs={"newsletter_slug": newsletter.slug},
        ),
        urlencode({"email": form.data.get("email", "")}),
    )
    return HttpResponse(url)


def newsletter_subscribe_request(request, newsletter_slug=None):
    newsletter = get_object_or_404(
        Newsletter, slug=newsletter_slug or settings.DEFAULT_NEWSLETTER
    )
    user = None
    if request.user.is_authenticated:
        user = request.user

    if request.method == "POST":
        form = NewsletterForm(
            data=request.POST,
            request=request,
        )
        if form.is_valid():
            result, subscriber = form.save(newsletter, user)

            if result == SubscriptionResult.CONFIRM:
                messages.add_message(
                    request,
                    messages.INFO,
                    _("You have received an email to confirm your subscription."),
                )

            return get_redirect(request, default="/")
        else:
            messages.add_message(
                request, messages.WARNING, _("Please correct the errors below.")
            )
    else:
        form = NewsletterForm(
            request=request,
            initial={
                "email": request.GET.get("email", ""),
                "reference": request.GET.get("reference", ""),
                "keyword": request.GET.get("keyword", ""),
                "next": request.GET.get("next", ""),
            },
        )

    return render(
        request,
        "fds_newsletter/subscribe.html",
        {"newsletter": newsletter, "form": form},
    )


def confirm_subscribe(request, newsletter_slug=None, pk=None, activation_code=None):
    newsletter = get_object_or_404(Newsletter, slug=newsletter_slug)
    subscriber = get_object_or_404(
        Subscriber,
        newsletter=newsletter,
        pk=pk,
        activation_code=activation_code,
    )
    if subscriber.unsubscribed:
        messages.add_message(
            request,
            messages.WARNING,
            _("You need to re-subscribe below to receive this newsletter."),
        )
        return redirect(newsletter.url or "/")

    subscriber.subscribe()
    messages.add_message(
        request, messages.INFO, _("You now receive the %s.") % newsletter.title
    )

    return redirect(newsletter.subscribed_url or "/")


SUBSCRIBER_SESSION_KEY = "subscriber_id"


def confirm_unsubscribe(request, newsletter_slug=None, pk=None, activation_code=None):
    newsletter = get_object_or_404(Newsletter, slug=newsletter_slug)
    subscriber = get_object_or_404(
        Subscriber, newsletter=newsletter, pk=pk, activation_code=activation_code
    )
    if request.method == "POST":
        subscriber.unsubscribe(
            method="unsubscribe-link", reference=request.GET.get("pk_campaign", "")
        )
        if not request.user.is_authenticated:
            request.session[SUBSCRIBER_SESSION_KEY] = subscriber.id

        return redirect(
            reverse(
                "newsletter_unsubscribe_feedback",
                kwargs={"newsletter_slug": newsletter.slug},
            )
        )
    return render(
        request,
        "fds_newsletter/unsubscribe.html",
        {"form_action": request.get_full_path()},
    )


def _get_subscriber_from_request(request, newsletter):
    subscriber = None
    if request.user.is_authenticated:
        subscriber = get_object_or_404(
            Subscriber, newsletter=newsletter, user=request.user
        )
    else:
        subscriber_id = request.session.get(SUBSCRIBER_SESSION_KEY)
        if subscriber_id:
            subscriber = get_object_or_404(
                Subscriber,
                newsletter=newsletter,
                id=subscriber_id,
            )

    if not subscriber:
        raise Http404
    return subscriber


def unsubscribe_feedback(request, newsletter_slug=None):
    newsletter = get_object_or_404(Newsletter, slug=newsletter_slug)
    subscriber = _get_subscriber_from_request(request, newsletter)

    # make sure the user unsubscribed, and the unsubscription happened recently
    # and the survey has been filled out yet
    if (
        subscriber.unsubscribed is None
        or subscriber.unsubscribed < timezone.now() - timedelta(hours=1)
        or UnsubscribeFeedback.objects.filter(
            subscriber=subscriber, newsletter=newsletter
        ).exists()
    ):
        if request.user.is_authenticated:
            return redirect("account-settings")
        raise Http404

    if request.method == "POST":
        form = UnsubscribeFeedbackForm(request.POST)
        if form.is_valid():
            feedback = form.save(commit=False)
            feedback.subscriber = subscriber
            feedback.newsletter = newsletter
            feedback.save()

            messages.add_message(
                request, messages.SUCCESS, _("Thank you for your feedback!")
            )

            return redirect(newsletter.unsubscribed_url or "/")
    else:
        form = UnsubscribeFeedbackForm()

    return render(
        request,
        "fds_newsletter/unsubscribe_feedback.html",
        {
            "form": form,
            "newsletter": newsletter,
            "subscriber": subscriber,
            "breadcrumbs_background": "blue-10",
            "breadcrumbs": [
                (_("Newsletter"), "/newsletter/"),
                (newsletter.title, newsletter.url),
            ],
        },
    )


@require_POST
def undo_unsubscribe(request, newsletter_slug=None):
    newsletter = get_object_or_404(Newsletter, slug=newsletter_slug)
    subscriber: Subscriber = _get_subscriber_from_request(request, newsletter)
    if (
        subscriber.unsubscribed is None
        or subscriber.unsubscribed < timezone.now() - timedelta(hours=1)
    ):
        messages.add_message(
            request, messages.WARNING, _("We could not find a recent unsubscription.")
        )
        if request.user.is_authenticated:
            return redirect("account-settings")
        raise Http404
    subscriber.data["undo_subscribe"] = timezone.now().isoformat()
    subscriber.subscribe()

    messages.add_message(request, messages.INFO, _("We subscribed you again."))

    return redirect(newsletter.subscribed_url or "/")


def unsegment(request, newsletter_slug, pk, activation_code, segment_id):
    newsletter = get_object_or_404(Newsletter, slug=newsletter_slug)
    subscriber = get_object_or_404(
        Subscriber,
        newsletter=newsletter,
        pk=pk,
        activation_code=activation_code,
        unsubscribed=None,
    )
    segment = get_object_or_404(Segment, id=segment_id, user_editable=True)

    subscriber_tags = subscriber.tags.all()
    segment_tags = segment.tags.all()
    subscriber_has_tags = set(segment_tags) & set(subscriber_tags)
    if not subscriber_has_tags:
        messages.add_message(
            request, messages.INFO, _("You are not subscribed to this topic.")
        )
        return redirect(newsletter.subscribed_url or "/")

    if request.method == "POST":
        subscriber.tags.remove(*segment_tags)
        subscriber.data.setdefault("segments_removed", {})
        subscriber.data["segments_removed"][f"{segment.id}"] = (
            timezone.now().isoformat()
        )
        subscriber.save()
        return (
            redirect("newsletter_unsubscribed")
            + "?"
            + urlencode({"email": subscriber.get_email()})
        )

    return render(
        request,
        "fds_newsletter/unsubscribe.html",
        {"form_action": request.get_full_path()},
    )


def unsubscribed(request):
    email = request.GET.get("email", "")
    return render(request, "fds_newsletter/unsubscribed.html", {"email": email})


def legacy_unsubscribe(request, newsletter_slug=None, email=None, activation_code=None):
    newsletter = get_object_or_404(Newsletter, slug=newsletter_slug)
    subscriber = get_object_or_404(
        Subscriber, newsletter=newsletter, email=email, activation_code=activation_code
    )
    return redirect(subscriber.get_unsubscribe_url())


@require_POST
@login_required
def newsletter_user_settings(request):
    form = NewslettersUserForm(request.user, request.POST)
    if form.is_valid():
        previously_subscribed = set(subscribed_newsletters(request.user))
        chosen_newsletters = set(form.cleaned_data["newsletters"])
        form.save()

        unsubscribed = previously_subscribed - chosen_newsletters

        if len(unsubscribed) == 1:
            return redirect(
                reverse(
                    "newsletter_unsubscribe_feedback",
                    kwargs={"newsletter_slug": unsubscribed.pop().slug},
                )
            )
        elif len(unsubscribed) > 1:
            unsubscribed_slugs = [nl.slug for nl in unsubscribed]

            if settings.DEFAULT_NEWSLETTER in unsubscribed_slugs:
                return redirect(
                    reverse(
                        "newsletter_unsubscribe_feedback",
                        kwargs={"newsletter_slug": settings.DEFAULT_NEWSLETTER},
                    )
                )

        messages.add_message(
            request,
            messages.SUCCESS,
            _("Your newsletter subscriptions have been updated."),
        )
    else:
        messages.add_message(request, messages.ERROR, form.errors)

    return redirect("account-settings")


def manage_subscriptions(request, newsletter_slug, pk, activation_code):
    newsletter = get_object_or_404(Newsletter, slug=newsletter_slug)
    subscriber = get_object_or_404(
        Subscriber, newsletter=newsletter, pk=pk, activation_code=activation_code
    )
    subscribers = (
        Subscriber.objects.filter(
            user=subscriber.user, email=subscriber.email, subscribed__isnull=False
        )
        .select_related("newsletter")
        .prefetch_related("tags")
    )
    for subscriber in subscribers:
        subscribed_segments = Segment.objects.filter(
            user_editable=True, tags__in=subscriber.tags.all()
        ).distinct()
        subscriber.subscribed_segments = subscribed_segments

    return render(
        request,
        "fds_newsletter/manage.html",
        {
            "subscribers": subscribers,
            "reference": request.GET.get("pk_campaign", ""),
        },
    )
