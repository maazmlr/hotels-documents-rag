"""Descriptive hotel content. Prices, availability and bookings live elsewhere."""
from django.db import models


def lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


class HotelInfo(models.Model):
    """The hotel's profile. There is only ever one row."""

    name = models.CharField(max_length=150)
    short_name = models.CharField(max_length=100, blank=True)
    tagline = models.CharField(max_length=200, blank=True)
    type = models.CharField(max_length=100, blank=True)
    category = models.CharField(max_length=200, blank=True)
    location = models.CharField(max_length=200, blank=True)
    address = models.CharField(max_length=300, blank=True)
    short_description = models.TextField(blank=True)
    long_description = models.TextField(blank=True, help_text='Separate paragraphs with a blank line.')
    languages = models.TextField(blank=True, help_text='One per line.')
    target_guests = models.TextField(blank=True, help_text='One per line.')

    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    website = models.CharField(max_length=200, blank=True)
    reception_hours = models.CharField(max_length=100, blank=True)
    enquiry_hours = models.CharField(max_length=100, blank=True)
    instagram = models.CharField(max_length=100, blank=True)
    facebook = models.CharField(max_length=100, blank=True)

    sample_notice = models.TextField(blank=True)
    policies_notice = models.TextField(blank=True)

    class Meta:
        verbose_name_plural = 'hotel info'

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Facility(models.Model):
    title = models.CharField(max_length=100)
    description = models.TextField()
    icon = models.CharField(max_length=30, blank=True)
    group = models.CharField(max_length=100, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name_plural = 'facilities'

    def __str__(self):
        return self.title


class Policy(models.Model):
    title = models.CharField(max_length=100)
    items = models.TextField(help_text='One rule per line.')
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name_plural = 'policies'

    def __str__(self):
        return self.title


class Faq(models.Model):
    question = models.CharField(max_length=200)
    answer = models.TextField()
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'FAQ'
        verbose_name_plural = 'FAQs'

    def __str__(self):
        return self.question


class PageText(models.Model):
    slug = models.SlugField(unique=True, help_text='Page identifier, e.g. "home" or "rooms".')
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    body = models.TextField(blank=True, help_text='Separate paragraphs with a blank line.')
    notice = models.TextField(blank=True)

    class Meta:
        ordering = ['slug']

    def __str__(self):
        return self.slug


class Photo(models.Model):
    class Placement(models.TextChoices):
        HERO = 'hero', 'Home page hero'
        ABOUT = 'about', 'About'
        FACILITIES = 'facilities', 'Facilities'
        GALLERY = 'gallery', 'Gallery'

    placement = models.CharField(max_length=20, choices=Placement.choices)
    image = models.ImageField(upload_to='photos/')
    alt = models.CharField(max_length=200)
    caption = models.CharField(max_length=200, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['placement', 'order', 'id']

    def __str__(self):
        return f'{self.get_placement_display()}: {self.caption or self.alt}'
