from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from apps.planning.models import Season, TrainerSeasonAvailability, ensure_provisional_trainer_availability


class ProvisionalTrainerAvailabilityTests(TestCase):
    def setUp(self):
        self.season = Season.objects.create(
            name='Provisional trainer test', starts_on=date(2026, 11, 21),
            ends_on=date(2027, 1, 23), lesson_day='sat', lesson_count=10,
        )
        self.trainer_group, _ = Group.objects.get_or_create(name='MHAV - Trainer')

    def trainer(self, username, *, active=True, usable_password=False):
        user = get_user_model().objects.create_user(username=username, password='initial-pass')
        if not usable_password:
            user.set_unusable_password()
        user.is_active = active
        user.save()
        user.groups.add(self.trainer_group)
        return user

    def test_active_password_disabled_trainer_is_automatically_available(self):
        trainer = self.trainer('provisional')
        self.assertEqual(ensure_provisional_trainer_availability(self.season), 1)
        availability = TrainerSeasonAvailability.objects.get(season=self.season, trainer=trainer)
        self.assertEqual(availability.response, TrainerSeasonAvailability.Response.ALL)
        self.assertEqual(availability.available_count, 10)
        self.assertEqual(ensure_provisional_trainer_availability(self.season), 0)

    def test_inactive_trainer_is_not_treated_as_provisional(self):
        trainer = self.trainer('suspended', active=False)
        ensure_provisional_trainer_availability(self.season)
        self.assertFalse(TrainerSeasonAvailability.objects.filter(season=self.season, trainer=trainer).exists())

    def test_active_trainer_with_password_does_not_get_automatic_response(self):
        trainer = self.trainer('normal', usable_password=True)
        ensure_provisional_trainer_availability(self.season)
        self.assertFalse(TrainerSeasonAvailability.objects.filter(season=self.season, trainer=trainer).exists())

    def test_existing_response_is_not_overwritten(self):
        trainer = self.trainer('existing')
        availability = TrainerSeasonAvailability.objects.create(
            season=self.season, trainer=trainer,
            response=TrainerSeasonAvailability.Response.NONE,
        )
        ensure_provisional_trainer_availability(self.season)
        availability.refresh_from_db()
        self.assertEqual(availability.response, TrainerSeasonAvailability.Response.NONE)
