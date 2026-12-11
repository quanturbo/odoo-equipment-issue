from datetime import timedelta

from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.maintenance_equipment_issue import post_init_hook
from odoo.addons.maintenance_equipment_issue.models.maintenance_equipment import SKIP_ISSUE_SYNC

from .common import (
    DAYS_FROM_ISSUE_TO_FROZEN_NOW,
    DAYS_MEDIUM_AGO,
    DAYS_SHORT_AGO,
    FROZEN_ISSUE_DATE,
    FROZEN_NOW,
    EquipmentIssueCommon,
)

DAYS_AHEAD = 5


@tagged("post_install", "-at_install")
class TestEquipmentSync(EquipmentIssueCommon):

    def test_employee_change_on_equipment_closes_old_issue(self):
        old = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_MEDIUM_AGO))
        self.equipment_laptop.employee_id = self.employee_with_user

        self.assertEqual(old.state, "returned")
        self.assertEqual(old.return_date, self.today)

    def test_employee_change_on_equipment_opens_new_issue(self):
        self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_MEDIUM_AGO))
        self.equipment_laptop.employee_id = self.employee_with_user

        new = self._open_issues(self.equipment_laptop)
        self.assertEqual(new.employee_id, self.employee_with_user)
        self.assertEqual(new.issue_date, self.today)

    def test_client_context_flag_does_not_skip_sync(self):
        old = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_MEDIUM_AGO))
        self.equipment_laptop.with_user(self.user_manager).with_context(skip_issue_sync=True).write(
            {"employee_id": self.employee_with_user.id}
        )

        self.assertEqual(old.state, "returned")
        self.assertEqual(self._open_issues(self.equipment_laptop).employee_id, self.employee_with_user)

    def test_clearing_employee_on_equipment_closes_issue(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        self.equipment_laptop.employee_id = False

        self.assertEqual(issue.state, "returned")
        self.assertEqual(issue.return_date, self.today)
        self.assertFalse(self._open_issues(self.equipment_laptop))

    def test_equipment_created_with_employee_gets_issue(self):
        equipment = self._create_equipment(
            "Issue Test Monitor", "TST-ISSUE-0003", employee_id=self.employee_other.id
        )

        issue = self._open_issues(equipment)
        self.assertEqual(issue.employee_id, self.employee_other)
        self.assertEqual(issue.issue_date, equipment.assign_date)

    def test_used_by_department_closes_issue(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        self.equipment_laptop.equipment_assign_to = "department"

        self.assertFalse(self.equipment_laptop.employee_id)
        self.assertEqual(issue.state, "returned")
        self.assertFalse(self._open_issues(self.equipment_laptop))

    def test_departure_wizard_closes_issue(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        wizard = self.env["hr.departure.wizard"].with_context(
            active_ids=self.employee_other.ids
        ).create({})
        self.assertTrue(wizard.unassign_equipment)

        wizard.action_register_departure()

        self.assertFalse(self.equipment_laptop.employee_id)
        self.assertEqual(issue.state, "returned")

    def test_future_assign_date_gives_issue_dated_today(self):
        self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_MEDIUM_AGO))
        self.equipment_laptop.write({
            "employee_id": self.employee_with_user.id,
            "assign_date": self.today + timedelta(days=DAYS_AHEAD),
        })
        self.assertEqual(self._open_issues(self.equipment_laptop).issue_date, self.today)

        self.equipment_laptop.employee_id = self.employee_other
        self.assertEqual(self._open_issues(self.equipment_laptop).employee_id, self.employee_other)

    def test_past_assign_date_closes_old_issue_on_that_date(self):
        old = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_MEDIUM_AGO))
        given = self._days_ago(DAYS_SHORT_AGO)
        self.equipment_laptop.write({"employee_id": self.employee_with_user.id, "assign_date": given})

        self.assertEqual(old.return_date, given)
        self.assertEqual(self._open_issues(self.equipment_laptop).issue_date, given)

    def test_used_by_other_keeps_issue_and_days(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_MEDIUM_AGO))
        # hr_maintenance resets assign_date to today on this switch
        self.equipment_laptop.equipment_assign_to = "other"

        self.assertEqual(issue.state, "issued")
        self.assertEqual(self.equipment_laptop.days_assigned, DAYS_MEDIUM_AGO)
        self.assertEqual(issue.days_issued, DAYS_MEDIUM_AGO)

    def test_company_change_of_equipment_keeps_history_company(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        issue.action_return()
        company = issue.company_id
        other_company = self._create_other_company()

        self.equipment_laptop.company_id = other_company

        self.assertEqual(issue.company_id, company)

    def test_post_init_hook_creates_missing_issue(self):
        kept = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        equipment = self.env["maintenance.equipment"].with_context(skip_issue_sync=SKIP_ISSUE_SYNC).create({
            "name": "Issue Test Printer",
            "serial_no": "TST-ISSUE-0004",
            "employee_id": self.employee_other.id,
        })
        self.assertFalse(equipment.issue_ids)

        post_init_hook(self.env)

        issue = self._open_issues(equipment)
        self.assertEqual(issue.employee_id, self.employee_other)
        self.assertEqual(issue.issue_date, equipment.assign_date)
        self.assertEqual(self.equipment_laptop.issue_ids, kept)
        self.assertEqual(kept.state, "issued")

    def test_issue_count_counts_every_issue_of_equipment(self):
        first = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        first.action_return()
        self._create_issue(self.equipment_laptop, self.employee_with_user)

        self.assertEqual(self.equipment_laptop.issue_count, 2)
        self.assertEqual(self.equipment_drill.issue_count, 0)

    def test_issue_status_in_stock_without_holder(self):
        self.assertEqual(self.equipment_laptop.issue_status, "in_stock")

    def test_issue_status_issued_when_employee_holds(self):
        self._issue(self.equipment_laptop, self.employee_other)
        self.assertEqual(self.equipment_laptop.issue_status, "issued")

    def test_issue_status_issued_when_department_holds(self):
        self.equipment_laptop.equipment_assign_to = "department"
        self.equipment_laptop.department_id = self.department
        self.assertEqual(self.equipment_laptop.issue_status, "issued")

    def test_days_assigned_counts_from_assign_date(self):
        with freeze_time(FROZEN_NOW):
            self._issue(self.equipment_laptop, self.employee_other, FROZEN_ISSUE_DATE)
            self.assertEqual(self.equipment_laptop.days_assigned, DAYS_FROM_ISSUE_TO_FROZEN_NOW)

    def test_days_assigned_zero_without_employee(self):
        self.assertEqual(self.equipment_laptop.days_assigned, 0)

    def test_new_issue_refused_for_issued_equipment(self):
        self._issue(self.equipment_laptop, self.employee_other)
        with self.assertRaises(UserError):
            self.equipment_laptop.action_new_issue()

    def test_new_issue_action_defaults_equipment(self):
        action = self.equipment_laptop.action_new_issue()
        self.assertEqual(action["context"]["default_equipment_id"], self.equipment_laptop.id)

    def test_return_from_equipment_closes_issue(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        self.equipment_laptop.action_return_issue()

        self.assertEqual(issue.state, "returned")
        self.assertFalse(self.equipment_laptop.employee_id)

    def test_return_from_equipment_refused_without_issue(self):
        with self.assertRaises(UserError):
            self.equipment_laptop.action_return_issue()
