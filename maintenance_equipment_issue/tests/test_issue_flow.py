from datetime import timedelta

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import (
    DAYS_FROM_ISSUE_TO_FROZEN_NOW,
    DAYS_FROM_ISSUE_TO_RETURN,
    DAYS_MEDIUM_AGO,
    DAYS_SHORT_AGO,
    FROZEN_ISSUE_DATE,
    FROZEN_NOW,
    FROZEN_RETURN_DATE,
    EquipmentIssueCommon,
)

SEQUENCE_NAME_PATTERN = r"^ISS/\d{4}/\d{5}$"


@tagged("post_install", "-at_install")
class TestIssueFlow(EquipmentIssueCommon):

    def test_issue_puts_employee_and_assign_date_on_equipment(self):
        issue_date = self._days_ago(DAYS_MEDIUM_AGO)
        issue = self._issue(self.equipment_laptop, self.employee_other, issue_date)

        self.assertEqual(issue.state, "issued")
        self.assertEqual(self.equipment_laptop.employee_id, self.employee_other)
        self.assertEqual(self.equipment_laptop.assign_date, issue_date)
        self.assertEqual(self.equipment_laptop.equipment_assign_to, "employee")

    def test_issue_fills_issued_by_when_empty(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other, issued_by_id=False)
        issue.action_issue()
        self.assertEqual(issue.issued_by_id, self.env.user)

    def test_return_clears_equipment_and_sets_return_date(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_MEDIUM_AGO))
        issue.action_return()

        self.assertEqual(issue.state, "returned")
        self.assertEqual(issue.return_date, self.today)
        self.assertFalse(self.equipment_laptop.employee_id)
        self.assertFalse(self.equipment_laptop.assign_date)

    def test_return_keeps_entered_return_date(self):
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_MEDIUM_AGO))
        entered = self._days_ago(DAYS_SHORT_AGO)
        issue.return_date = entered
        issue.action_return()
        self.assertEqual(issue.return_date, entered)

    def test_name_comes_from_sequence(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other)
        self.assertRegex(issue.name, SEQUENCE_NAME_PATTERN)

    def test_department_taken_from_employee(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other)
        self.assertEqual(issue.department_id, self.department)

    def test_department_kept_when_employee_moves(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other)
        # the stored compute is lazy: store the value as a saved form would
        issue.flush_recordset(["department_id"])
        self.employee_other.department_id = self.env["hr.department"].create({"name": "Issue Test Office"})
        self.assertEqual(issue.department_id, self.department)

    def test_department_of_other_company_refused(self):
        other_company = self._create_other_company()
        other_department = self.env["hr.department"].create({
            "name": "Issue Test Branch Office",
            "company_id": other_company.id,
        })
        manager = new_test_user(
            self.env,
            login="issue_multi_company_manager",
            groups="maintenance.group_equipment_manager,base.group_multi_company",
            company_ids=[Command.set((self.env.company | other_company).ids)],
        )
        issue = self._create_issue(self.equipment_laptop, self.employee_other)
        issue = issue.with_user(manager).with_context(
            allowed_company_ids=(self.env.company | other_company).ids
        )
        with self.assertRaises(UserError):
            issue.write({"department_id": other_department.id})

    def test_department_of_other_company_not_copied_from_employee(self):
        other_company = self._create_other_company()
        self.department.company_id = other_company

        self.equipment_laptop.employee_id = self.employee_other

        issue = self._open_issues(self.equipment_laptop)
        self.assertEqual(issue.employee_id, self.employee_other)
        self.assertFalse(issue.department_id)

    def test_days_issued_counts_to_today_while_issued(self):
        with freeze_time(FROZEN_NOW):
            issue = self._issue(self.equipment_laptop, self.employee_other, FROZEN_ISSUE_DATE)
            self.assertEqual(issue.days_issued, DAYS_FROM_ISSUE_TO_FROZEN_NOW)

    def test_days_issued_counts_to_return_date_when_returned(self):
        with freeze_time(FROZEN_NOW):
            issue = self._issue(self.equipment_laptop, self.employee_other, FROZEN_ISSUE_DATE)
            issue.return_date = FROZEN_RETURN_DATE
            issue.action_return()
            self.assertEqual(issue.days_issued, DAYS_FROM_ISSUE_TO_RETURN)

    def test_days_issued_is_zero_in_draft(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_MEDIUM_AGO))
        self.assertEqual(issue.days_issued, 0)

    def test_issue_refused_when_not_draft(self):
        issue = self._issue(self.equipment_laptop, self.employee_other)
        with self.assertRaises(UserError):
            issue.action_issue()

    def test_return_refused_when_not_issued(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other)
        with self.assertRaises(UserError):
            issue.action_return()

    def test_issue_refused_for_future_date(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other, self.today + timedelta(days=1))
        with self.assertRaises(UserError):
            issue.action_issue()

    def test_return_refused_for_future_return_date(self):
        issue = self._issue(self.equipment_laptop, self.employee_other)
        issue.return_date = self.today + timedelta(days=1)
        with self.assertRaises(UserError):
            issue.action_return()
        self.assertEqual(issue.state, "issued")
        self.assertEqual(self.equipment_laptop.employee_id, self.employee_other)

    def test_issue_of_department_equipment_switches_to_employee(self):
        self.equipment_laptop.equipment_assign_to = "department"
        self.equipment_laptop.department_id = self.department
        issue = self._issue(self.equipment_laptop, self.employee_other, self._days_ago(DAYS_SHORT_AGO))

        self.assertEqual(self.equipment_laptop.equipment_assign_to, "employee")
        self.assertFalse(self.equipment_laptop.department_id)
        self.assertEqual(self.equipment_laptop.employee_id, self.employee_other)
        self.assertEqual(self.equipment_laptop.assign_date, issue.issue_date)
