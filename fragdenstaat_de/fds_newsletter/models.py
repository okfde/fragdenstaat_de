import codecs
import io
import logging
from datetime import timedelta
from functools import reduce

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sites.models import Site
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.utils.translation import gettext_lazy as _

from cms.models.pluginmodel import CMSPlugin
from flowcontrol.models import ActionBase
from taggit.managers import TaggableManager
from taggit.models import TagBase, TaggedItemBase
from taggit.utils import parse_tags
from treebeard.mp_tree import MP_Node

from froide.helper.email_sending import mail_registry
from froide.helper.email_utils import make_address

from . import subscribed, tag_subscriber, unsubscribed

logger = logging.getLogger(__name__)

REFERENCE_PREFIX = "newsletter-"

ACTIVATION_MAIL_DELAY = timedelta(minutes=5)

subscriber_confirm_email = mail_registry.register(
    "fds_newsletter/email/subscriber_confirm",
    ("name", "newsletter", "action_url", "unsubscribe_url"),
)

subscriber_batch_confirm_email = mail_registry.register(
    "fds_newsletter/email/subscriber_batch_confirm",
    ("name", "newsletter", "action_url", "unsubscribe_url"),
)


subscriber_already_email = mail_registry.register(
    "fds_newsletter/email/subscriber_already", ("name", "newsletter", "unsubscribe_url")
)

SUBSCRIBER_TAG_AUTOCOMPLETE_URL = reverse_lazy(
    "admin:fds_newsletter-subscribertag-autocomplete"
)


def get_email_context(subscriber):
    site = Site.objects.get_current()
    context = {
        "subscriber": subscriber,
        "newsletter": subscriber.newsletter,
        "site": site,
        "site_name": settings.SITE_NAME,
        "site_url": settings.SITE_URL,
        "domain": site.domain,
        "unsubscribe_url": subscriber.get_unsubscribe_url(),
        "manage_url": subscriber.get_unsubscribe_url(),
        "STATIC_URL": settings.STATIC_URL,
        "MEDIA_URL": settings.MEDIA_URL,
        "unsubscribe_reference": "{prefix}{pk}".format(
            prefix=REFERENCE_PREFIX, pk=subscriber.id
        ),
        "list_id": "newsletter/{id} <{id}.newsletter.{domain}>".format(
            id=subscriber.newsletter.slug, domain=site.domain
        ),
    }

    if subscriber.user:
        user = subscriber.user
        context.update(
            {
                "user": user,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "name": user.get_full_name(),
                "login_url": user.get_autologin_url("/"),
            }
        )
    else:
        context.update(
            {
                "name": subscriber.get_name(),
            }
        )
    return context


class NewsletterManager(models.Manager):
    def get_visible(self):
        return self.filter(visible=True)

    def get_default(self):
        return self.get_queryset().filter(slug=settings.DEFAULT_NEWSLETTER).first()


class Newsletter(models.Model):
    title = models.CharField(max_length=200, verbose_name=_("newsletter title"))
    slug = models.SlugField(db_index=True, unique=True)
    url = models.URLField(blank=True)
    subscribed_url = models.URLField(blank=True)
    unsubscribed_url = models.URLField(blank=True)

    description = models.TextField(blank=True)

    sender_email = models.EmailField(
        verbose_name=_("e-mail"), help_text=_("Sender e-mail")
    )
    sender_name = models.CharField(
        max_length=200, verbose_name=_("sender"), help_text=_("Sender name")
    )

    visible = models.BooleanField(default=True, verbose_name=_("visible"))

    confirm_template = models.ForeignKey(
        "fds_mailing.EmailTemplate",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    confirm_batch_template = models.ForeignKey(
        "fds_mailing.EmailTemplate",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    already_subscribed_template = models.ForeignKey(
        "fds_mailing.EmailTemplate",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    default_segment = models.ForeignKey(
        "Segment", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    objects = NewsletterManager()

    class Meta:
        verbose_name = _("newsletter")
        verbose_name_plural = _("newsletters")

    def __str__(self):
        return self.title

    def get_from_email(self):
        if not self.sender_email:
            return settings.DEFAULT_FROM_EMAIL
        return make_address(self.sender_email, name=self.sender_name)


class SubscriberTag(TagBase):
    class Meta:
        verbose_name = _("Subscriber Tag")
        verbose_name_plural = _("Subscriber Tags")


class TaggedSubscriber(TaggedItemBase):
    tag = models.ForeignKey(
        SubscriberTag, related_name="subscribers", on_delete=models.CASCADE
    )
    content_object = models.ForeignKey("Subscriber", on_delete=models.CASCADE)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Tagged Subscriber")
        verbose_name_plural = _("Tagged Subscribers")
        constraints = [
            models.UniqueConstraint(
                fields=["tag", "content_object"],
                name="unique_tagged_subscriber",
            )
        ]


def make_activation_code():
    return get_random_string(length=40)


class SubscriberManager(models.Manager):
    def get_subscribed(self):
        return self.get_queryset().filter(subscribed__isnull=False)


class Subscriber(models.Model):
    newsletter = models.ForeignKey(
        Newsletter,
        verbose_name=_("newsletter"),
        on_delete=models.CASCADE,
        related_name="subscribers",
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        blank=True,
        null=True,
        verbose_name=_("user"),
        on_delete=models.CASCADE,
        related_name="+",
    )

    name = models.CharField(_("name"), max_length=100, blank=True)
    email = models.EmailField(
        verbose_name=_("e-mail"), db_index=True, blank=True, null=True
    )
    send_html = models.BooleanField(default=True)

    created = models.DateTimeField(editable=False, default=timezone.now)

    last_activation_sent = models.DateTimeField(null=True, blank=True)

    activation_code = models.CharField(
        _("activation code"), max_length=40, default=make_activation_code
    )

    subscribed = models.DateTimeField(_("subscribe date"), null=True, blank=True)

    unsubscribed = models.DateTimeField(
        verbose_name=_("unsubscribe date"), null=True, blank=True
    )
    unsubscribe_method = models.CharField(max_length=255, blank=True)
    unsubscribe_reference = models.CharField(max_length=255, blank=True)
    email_hash = models.CharField(max_length=64, blank=True)

    form_url = models.CharField(max_length=1024, blank=True)
    reference = models.CharField(max_length=255, blank=True)
    keyword = models.CharField(max_length=255, blank=True)

    data = models.JSONField(blank=True, default=dict)

    tags = TaggableManager(through=TaggedSubscriber, blank=True)

    objects = SubscriberManager()

    class Meta:
        verbose_name = _("newsletter subscriber")
        verbose_name_plural = _("newsletter subscribers")
        ordering = ("-created",)
        constraints = [
            models.UniqueConstraint(
                fields=["newsletter", "user"],
                condition=models.Q(user__isnull=False),
                name="unique_user_newsletter",
            ),
            models.UniqueConstraint(
                fields=["newsletter", "email"],
                condition=models.Q(email__isnull=False),
                name="unique_email_newsletter",
            ),
            models.CheckConstraint(
                condition=models.Q(user__isnull=True, email__isnull=False)
                | models.Q(user__isnull=False, email__isnull=True)
                | models.Q(
                    user__isnull=True, email__isnull=True, unsubscribed__isnull=False
                ),
                name="newsletter_subscription_user_email",
            ),
            models.CheckConstraint(
                condition=~models.Q(
                    subscribed__isnull=False, unsubscribed__isnull=False
                ),
                name="newsletter_subscription_state",
            ),
        ]

    def __str__(self):
        return "{} <{}> ({})".format(self.id, self.get_email(), self.newsletter)

    def clean(self):
        nl_qs = Subscriber.objects.filter(newsletter=self.newsletter)
        if (
            self.email
            and nl_qs.exclude(id=self.id).filter(user__email=self.email).exists()
        ):
            raise ValidationError(_("User with that email already present."))
        elif (
            self.user
            and nl_qs.exclude(id=self.id).filter(email=self.user.email).exists()
        ):
            raise ValidationError(_("Email for this user already present."))

    def get_name(self):
        if self.user:
            return self.user.get_full_name()
        return self.name

    def get_email(self):
        if self.user:
            return self.user.email
        return self.email

    def is_reference(self):
        return {self.reference: True}

    def get_email_context(self):
        return get_email_context(self)

    def send_mail_intent(self, intent):
        context = self.get_email_context()
        return intent.send(
            email=self.email, user=self.user, context=context, priority=False
        )

    @property
    def can_email(self):
        return self.subscribed is not None

    def can_send_activation(self):
        return (
            not self.last_activation_sent
            or (timezone.now() - self.last_activation_sent) > ACTIVATION_MAIL_DELAY
        )

    def send_activation_email(self, batch=False, activation_template=None):
        if not self.can_send_activation():
            return

        context = self.get_email_context()
        context["action_url"] = self.get_subscribe_url()
        newsletter = self.newsletter

        if activation_template is not None:
            self.send_template(activation_template, context)
        elif batch:
            if (
                newsletter.confirm_batch_template
                and newsletter.confirm_batch_template.active
            ):
                self.send_template(newsletter.confirm_batch_template, context)
            else:
                self.send_intent(subscriber_batch_confirm_email, context)
        else:
            if newsletter.confirm_template and newsletter.confirm_template.active:
                self.send_template(newsletter.confirm_template, context)
            else:
                self.send_intent(subscriber_confirm_email, context)

        self.last_activation_sent = timezone.now()
        self.save()

    def send_already_email(self):
        if not self.can_send_activation():
            return

        context = self.get_email_context()
        newsletter = self.newsletter
        if (
            newsletter.already_subscribed_template
            and newsletter.already_subscribed_template.active
        ):
            self.send_template(newsletter.already_subscribed_template, context)
        else:
            self.send_intent(subscriber_already_email, context)
        self.last_activation_sent = timezone.now()
        self.save()

    def send_template(self, template, context):
        template.send(
            self.email,
            context=context,
            user=self.user,
            from_email=self.newsletter.get_from_email(),
            priority=True,
        )

    def send_intent(self, email_intent, context):
        email_intent.send(
            email=self.email,
            user=self.user,
            from_email=self.newsletter.get_from_email(),
            context=context,
            ignore_active=True,
            priority=True,
        )

    def get_subscribe_url(self):
        return settings.SITE_URL + reverse(
            "newsletter_confirm_subscribe",
            kwargs={
                "newsletter_slug": self.newsletter.slug,
                "pk": self.pk,
                "activation_code": self.activation_code,
            },
        )

    def get_unsubscribe_url(self, reference=""):
        unsub_ref = ""
        if reference:
            unsub_ref = f"?pk_campaign={reference}"
        if self.user:
            return f"{self.user.get_autologin_url(reverse('account-settings'))}{unsub_ref}#newsletter"
        return (
            settings.SITE_URL
            + reverse(
                "newsletter_confirm_unsubscribe",
                kwargs={
                    "newsletter_slug": self.newsletter.slug,
                    "pk": self.pk,
                    "activation_code": self.activation_code,
                },
            )
            + unsub_ref
        )

    def get_manage_url(self, reference=""):
        ref = ""
        if reference:
            ref = f"?pk_campaign={reference}"
        return (
            settings.SITE_URL
            + reverse(
                "newsletter_manage_subscriptions",
                kwargs={
                    "newsletter_slug": self.newsletter.slug,
                    "pk": self.pk,
                    "activation_code": self.activation_code,
                },
            )
            + ref
        )

    def get_unsegment_url(self, segment: "Segment", reference=""):
        unsub_ref = ""
        if reference:
            unsub_ref = f"?pk_campaign={reference}"
        return (
            settings.SITE_URL
            + reverse(
                "newsletter_unsegment",
                kwargs={
                    "newsletter_slug": self.newsletter.slug,
                    "pk": self.pk,
                    "activation_code": self.activation_code,
                    "segment_id": segment.id,
                },
            )
            + unsub_ref
        )

    def find_user(self):
        User = get_user_model()
        try:
            return User.objects.get(email=self.email, is_active=True)
        except User.DoesNotExist:
            return

    def find_user_subscriber(self, user):
        try:
            return Subscriber.objects.get(newsletter=self.newsletter, user=user)
        except Subscriber.DoesNotExist:
            pass

    def subscribe(self, reference="", keyword="", batch=False):
        if self.email:
            # Check for existing user / subscriber
            user = self.find_user()
            if user:
                user_subscriber = self.find_user_subscriber(user)
                if user_subscriber:
                    # remove subscriber in favour of found one
                    self.delete()
                    user_subscriber.subscribe()
                    return user_subscriber
                else:
                    # Switch subscriber to user
                    self.email = None
                    self.user = user
                    if self.subscribed:
                        self.save()

        if self.subscribed:
            return self

        self.unsubscribed = None
        self.subscribed = timezone.now()
        if reference:
            self.reference = reference
        if keyword:
            self.keyword = keyword

        self.save()

        if self.user:
            # Delete alternate email subscribers
            Subscriber.objects.filter(
                newsletter=self.newsletter, email=self.user.email.lower()
            ).delete()
        subscribed.send(sender=self, batch=batch)
        return self

    def unsubscribe(self, method="", reference=""):
        if self.unsubscribed:
            return
        self.subscribed = None
        self.unsubscribed = timezone.now()
        self.unsubscribe_method = method
        self.unsubscribe_reference = reference
        self.save()
        unsubscribed.send(sender=self)

    def update_tags(self):
        add_tags = set()
        remove_tags = set()
        # Collect tags from all sources
        for _receiver, response in tag_subscriber.send(self, email=self.get_email()):
            if not response:
                continue
            add, remove = response
            add_tags |= add
            remove_tags |= remove

        # Apply tags
        if add_tags:
            self.tags.add(*add_tags)
        if remove_tags:
            self.tags.remove(*remove_tags)


class TaggedSegment(TaggedItemBase):
    tag = models.ForeignKey(
        SubscriberTag, related_name="segments", on_delete=models.CASCADE
    )
    content_object = models.ForeignKey("Segment", on_delete=models.CASCADE)

    class Meta:
        verbose_name = _("Tagged Segment")
        verbose_name_plural = _("Tagged Segments")


class Segment(MP_Node):
    name = models.CharField(max_length=200, verbose_name=_("name"))
    description = models.TextField(blank=True)
    created = models.DateTimeField(editable=False, default=timezone.now)

    tags = TaggableManager(
        through=TaggedSegment,
        verbose_name=_("contains subscribers with all of these"),
    )
    negate = models.BooleanField(default=False, verbose_name=_("negate tags"))
    archived = models.DateTimeField(null=True, blank=True)
    user_editable = models.BooleanField(default=False)

    node_order_by = ["name"]

    class Meta:
        verbose_name = _("segment")
        verbose_name_plural = _("segments")

    def __str__(self):
        return self.name

    def clean(self):
        if self.negate and self.user_editable:
            raise ValidationError(_("Cannot negate and be user editable"))

    def get_subscribers(self, newsletter=None):
        qs = Subscriber.objects.filter(subscribed__isnull=False)
        if newsletter is not None:
            qs = qs.filter(newsletter=newsletter)
        return self.filter_subscribers(qs)

    def filter_subscribers(self, qs):
        # AND-Filter by tags
        for tag in self.tags.all():
            if self.negate:
                qs = qs.exclude(taggedsubscriber__tag=tag)
            else:
                qs = qs.filter(taggedsubscriber__tag=tag)

        # AND-Filter by children
        children = self.get_children()
        if children:
            children_qs = [
                child.filter_subscribers(qs).order_by() for child in children
            ]
            out_qs = reduce(lambda x, y: x & y, children_qs)
            return out_qs
        return qs


class ArchivedSegment(Segment):
    class Meta:
        proxy = True


UNSUBSCRIBE_REASONS = [
    ("too_much", _("I received too many emails")),
    ("expected_updates", _("I expected more updates regarding certain campaings")),
    ("specific_request", _("I only signed up regarding a specific FOI request")),
    ("not_interested", _("The topics are not interesting to me")),
    ("dislike", _("I don't like your work anymore")),
    ("other", _("Other")),
]


class UnsubscribeFeedback(models.Model):
    reason = models.CharField(
        verbose_name=_("Reason"), max_length=50, choices=UNSUBSCRIBE_REASONS
    )
    comment = models.TextField(verbose_name=_("Comment"), blank=True)
    created = models.DateTimeField(auto_now_add=True)

    newsletter = models.ForeignKey(Newsletter, on_delete=models.CASCADE)

    # only stored for one hour, to prevent spam
    subscriber = models.ForeignKey(
        Subscriber, blank=True, null=True, on_delete=models.CASCADE
    )

    class Meta:
        verbose_name = _("Newsletter Unsubscribe Feedback")
        constraints = [
            models.UniqueConstraint(
                fields=["subscriber", "newsletter"], name="unique_feedback_subscriber"
            )
        ]


class SubscriberImport(models.Model):
    label = models.CharField(max_length=255, blank=True)
    created = models.DateTimeField(default=timezone.now)
    newsletter = models.ForeignKey(Newsletter, on_delete=models.CASCADE)
    data_file = models.FileField(
        help_text=_(
            "CSV file with 'email' and optional 'name' or 'first_name', 'last_name' and 'tags' columns."
        ),
        upload_to="newsletter_import",
    )
    reference = models.CharField(blank=True, max_length=255)
    tags = models.CharField(blank=True, max_length=255)
    new_tags = models.CharField(blank=True, max_length=255)
    data_columns = models.TextField(blank=True)
    email_confirmed = models.BooleanField(default=False)
    activation_template = models.ForeignKey(
        "fds_mailing.EmailTemplate", null=True, blank=True, on_delete=models.SET_NULL
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL
    )
    started = models.DateTimeField(null=True, blank=True)
    completed = models.DateTimeField(null=True, blank=True)
    row_count = models.IntegerField(null=True, blank=True)
    imported_count = models.IntegerField(null=True, blank=True)

    class Meta:
        verbose_name = _("Subscriber Import")
        verbose_name_plural = _("Subscriber Imports")
        ordering = ("-created",)

    def __str__(self):
        return f"{self.reference} ({self.created})"

    def clean(self):
        if not self.email_confirmed and not self.activation_template:
            raise ValidationError(
                _("If email not confirmed, you need to provide an activation template")
            )

    def start_import(self):
        from .tasks import run_subscriber_import

        if self.started or self.completed:
            raise ValueError("Already started or completed")

        self.started = timezone.now()
        self.save(update_fields=["started"])
        transaction.on_commit(lambda: run_subscriber_import.delay(self.pk))

    def run_import(self):
        from .utils import import_csv

        if self.completed:
            return

        tags = parse_tags(self.tags)
        new_tags = parse_tags(self.new_tags)
        new_tags.append("imported")
        data_columns = [
            c for col in self.data_columns.splitlines() if (c := col.strip())
        ]

        with self.data_file.open(mode="rb") as fh:
            raw = fh.read(32)
            fh.seek(0)
            if raw.startswith(codecs.BOM_UTF8):
                encoded_fh = io.TextIOWrapper(fh, encoding="utf-8-sig")
            else:
                encoded_fh = io.TextIOWrapper(fh, encoding="utf-8")

            row_count, imported_count = import_csv(
                encoded_fh,
                self.newsletter,
                reference=self.reference,
                tags=tags,
                new_tags=new_tags,
                data_columns=data_columns,
                email_confirmed=self.email_confirmed,
                activation_template=self.activation_template,
            )
        self.completed = timezone.now()
        self.row_count = row_count
        self.imported_count = imported_count
        self.save(update_fields=["completed", "row_count", "imported_count"])


class NewsletterCMSPlugin(CMSPlugin):
    newsletter = models.ForeignKey(
        Newsletter, related_name="+", on_delete=models.CASCADE, null=True, blank=True
    )
    fallback = models.BooleanField(default=False)

    def __str__(self):
        return str(self.newsletter)


class SubscribeToNewsletterActionConfig(ActionBase):
    newsletter = models.ForeignKey(Newsletter, on_delete=models.CASCADE)
    email_confirmed = models.BooleanField(default=False)
    reference = models.CharField(blank=True, max_length=255)

    def __str__(self):
        return _("Subscribe to newsletter {newsletter} ({confirmation})").format(
            newsletter=self.newsletter,
            confirmation=_("email already confirmed")
            if self.email_confirmed
            else _("email needs confirmation"),
        )


class SubscriberTagActionConfig(ActionBase):
    tag = models.ForeignKey(
        SubscriberTag,
        on_delete=models.CASCADE,
        verbose_name=_("Subscriber Tag"),
    )
    remove = models.BooleanField(
        default=False,
        verbose_name=_("Remove tag"),
        help_text=_(
            "If checked will remove the tag from the subscriber instead of adding it."
        ),
    )

    def __str__(self):
        if self.remove:
            return _("Remove tag {tag}").format(tag=self.tag)
        else:
            return _("Add tag {tag}").format(tag=self.tag)


class InSegmentActionConfig(ActionBase):
    segment = models.ForeignKey(
        Segment,
        on_delete=models.PROTECT,
        verbose_name=_("Segment"),
    )
    negate = models.BooleanField(
        default=False,
        verbose_name=_("Negate condition"),
        help_text=_("If not in segment"),
    )

    def __str__(self):
        if self.negate:
            return _("If not in segment '{segment}'").format(segment=self.segment)
        else:
            return _("If in segment '{segment}'").format(segment=self.segment)


class HasTagActionConfig(ActionBase):
    tag = models.ForeignKey(
        SubscriberTag,
        on_delete=models.PROTECT,
        verbose_name=_("Subscriber Tag"),
    )
    negate = models.BooleanField(
        default=False,
        verbose_name=_("Negate condition"),
        help_text=_("If doesn't have tag"),
    )

    def __str__(self):
        if self.negate:
            return _("If doesn't have tag '{tag}'").format(tag=self.tag)
        else:
            return _("If has tag '{tag}'").format(tag=self.tag)
