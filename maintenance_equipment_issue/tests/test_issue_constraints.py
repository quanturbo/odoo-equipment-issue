from psycopg2.errors import CheckViolation, UniqueViolation

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DAYS_LONG_AGO, DAYS_MEDIUM_AGO, DAYS_SHORT_AGO, EquipmentIssueCommon

# a back-dated issue that starts between the issue and the return of an older one
DAYS_INSIDE_RETURNED_PERIOD = 20


@tagged("post_install", "-at_install")
class TestIssueConstraints(EquipmentIssueCommon):

    def test_second_issue_of_same_equipment_refused(self):
        self._issue(self.equipment_laptop, self.employee_other)
        second = self._create_issue(self.equipment_laptop, self.employee_with_user)
        with self.assertRaises(ValidationError):
            second.action_issue()

    def test_database_index_refuses_second_open_issue(self):
        self._issue(self.equipment_laptop, self.employee_other)
        self.env.flush_all()
        # create() inserts the row before the Python constraint runs,
        # so only the partial unique index can stop it
        with self.assertRaises(UniqueViolation), mute_logger("odoo.sql_db"):
            self._create_issue(self.equipment_laptop, self.employee_with_user, state="issued")

    def test_backdated_issue_overlapping_returned_period_refused(self):
        first = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_LONG_AGO))
        first.return_date = self._days_ago(DAYS_MEDIUM_AGO)
        first.action_return()

        backdated = self._create_issue(
            self.equipment_laptop, self.employee_with_user, self._days_ago(DAYS_INSIDE_RETURNED_PERIOD)
        )
        with self.assertRaises(ValidationError):
            backdated.action_issue()

    def test_same_day_return_and_reissue_allowed(self):
        first = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        first.action_return()

        second = self._issue(self.equipment_laptop, self.employee_with_user, self.today)

        self.assertEqual(first.return_date, second.issue_date)
        self.assertEqual(second.state, "issued")
        self.assertEqual(self.equipment_laptop.employee_id, self.employee_with_user)

    def test_return_date_before_issue_date_refused(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        with self.assertRaises(CheckViolation), mute_logger("odoo.sql_db"):
            issue.return_date = self._days_ago(DAYS_MEDIUM_AGO)
            issue.action_return()

    def test_returned_issue_cannot_be_changed(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        issue.action_return()
        with self.assertRaises(UserError):
            issue.employee_id = self.employee_with_user

    def test_returned_issue_note_can_be_changed(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        issue.action_return()
        issue.note = "Returned with a scratched lid"
        self.assertEqual(issue.note, "Returned with a scratched lid")

    def test_issued_issue_employee_cannot_be_changed(self):
        issue = self._issue(self.equipment_laptop, self.employee_other)
        with self.assertRaises(UserError):
            issue.employee_id = self.employee_with_user

    def test_issued_issue_act_fields_cannot_be_changed(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))
        other_department = self.env["hr.department"].create({"name": "Issue Test Office"})
        for vals in (
            {"issue_date": self._days_ago(DAYS_MEDIUM_AGO)},
            {"issued_by_id": self.user_manager.id},
            {"department_id": other_department.id},
        ):
            with self.subTest(field=next(iter(vals))), self.assertRaises(UserError):
                issue.write(vals)

    def test_state_of_draft_cannot_be_written(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other)
        with self.assertRaises(UserError):
            issue.with_user(self.user_manager).write({"state": "issued"})

    def test_state_of_issued_cannot_be_written(self):
        issue = self._issue(self.equipment_laptop, self.employee_other)
        with self.assertRaises(UserError):
            issue.with_user(self.user_manager).write({"state": "draft"})

    def test_issue_cannot_be_created_issued(self):
        with self.assertRaises(UserError):
            self._create_issue(
                self.equipment_laptop, self.employee_other, user=self.user_manager, state="issued"
            )

    def test_issue_created_with_issued_default_stays_draft(self):
        issue = self.Issue.with_user(self.user_manager).with_context(default_state="issued").create({
            "equipment_id": self.equipment_laptop.id,
            "employee_id": self.employee_other.id,
        })
        self.assertEqual(issue.state, "draft")

    def test_issued_issue_name_cannot_be_changed(self):
        issue = self._issue(self.equipment_laptop, self.employee_other)
        with self.assertRaises(UserError):
            issue.with_user(self.user_manager).write({"name": "FAKE/0001"})

    def test_returned_issue_needs_return_date(self):
        issue = self._issue(self.equipment_laptop, self.employee_other)
        with self.assertRaises(CheckViolation), mute_logger("odoo.sql_db"):
            issue.write({"state": "returned"})
            issue.flush_recordset()

    def test_issued_issue_cannot_be_deleted(self):
        issue = self._issue(self.equipment_laptop, self.employee_other)
        with self.assertRaises(UserError):
            issue.unlink()

    def test_draft_issue_can_be_deleted(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other)
        issue.unlink()
        self.assertFalse(issue.exists())
