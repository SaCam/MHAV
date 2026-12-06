from django.template.loader import get_template
from django.test import SimpleTestCase


class ApplicationDetailRedesignTests(SimpleTestCase):
    def test_current_placement_is_visible(self):
        source = get_template('planning/application_detail.html').template.source
        self.assertIn('placement_group.season.name', source)
        self.assertIn('placement_group.name', source)
        self.assertIn('placement_state == \'concept\'', source)
        self.assertIn('placement_state == \'definitief\'', source)

    def test_actions_are_conditional(self):
        source = get_template('planning/application_detail.html').template.source
        self.assertIn('{% if can_change_draft %}', source)
        self.assertNotIn('{% if can_confirm_placement %}', source)
        self.assertIn('{% if needs_season_consent %}', source)

    def test_email_side_effects_are_explained(self):
        source = get_template('planning/application_detail.html').template.source
        self.assertIn('geen e-mail', source)
        self.assertIn('plaatsingsmail', source)

    def test_payment_actions_are_on_planning_board(self):
        detail = get_template('planning/application_detail.html').template.source
        board = get_template('planning/board_participant.html').template.source
        self.assertIn('payment.get_status_display', detail)
        self.assertNotIn("'planning:application_confirm'", detail)
        self.assertIn("'planning:application_confirm'", board)
        self.assertIn('{% if item.proposed_group_id %}', board)
        self.assertIn('{% if item.linked_enrollment_id %}', board)
        self.assertIn('item.payment_request_retry', board)
