from datetime import date, timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user

ISSUE_MODEL = "maintenance.equipment.issue"
ACT_REPORT_XMLID = "maintenance_equipment_issue.action_report_equipment_issue_act"
EQUIPMENT_COST = 1200.0

DAYS_SHORT_AGO = 3
DAYS_MEDIUM_AGO = 10
DAYS_LONG_AGO = 30

# a fixed calendar for the day counters; noon keeps the date stable in any timezone
FROZEN_NOW = "2026-03-31 12:00:00"
FROZEN_ISSUE_DATE = date(2026, 3, 1)
FROZEN_RETURN_DATE = date(2026, 3, 11)
DAYS_FROM_ISSUE_TO_FROZEN_NOW = 30
DAYS_FROM_ISSUE_TO_RETURN = 10


class EquipmentIssueCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Issue = cls.env[ISSUE_MODEL]
        cls.today = fields.Date.context_today(cls.Issue)

        cls.user_employee = new_test_user(
            cls.env, login="issue_plain_user", groups="base.group_user", name="Petro Plain"
        )
        cls.user_manager = new_test_user(
            cls.env,
            login="issue_equipment_manager",
            groups="maintenance.group_equipment_manager",
            name="Maria Keeper",
        )

        cls.department = cls.env["hr.department"].create({"name": "Issue Test Workshop"})
        cls.employee_with_user = cls.env["hr.employee"].create({
            "name": "Taras Holder",
            "user_id": cls.user_employee.id,
        })
        cls.employee_other = cls.env["hr.employee"].create({
            "name": "Iryna Fitter",
            "department_id": cls.department.id,
        })

        cls.category = cls.env["maintenance.equipment.category"].create({"name": "Issue Test Laptops"})
        cls.equipment_laptop = cls._create_equipment("Issue Test Laptop", "TST-ISSUE-0001")
        cls.equipment_drill = cls._create_equipment("Issue Test Drill", "TST-ISSUE-0002")

    @classmethod
    def _create_equipment(cls, name, serial_no, **vals):
        return cls.env["maintenance.equipment"].create({
            "name": name,
            "category_id": cls.category.id,
            "model": "TM-14",
            "serial_no": serial_no,
            "cost": EQUIPMENT_COST,
            **vals,
        })

    def _days_ago(self, days):
        return self.today - timedelta(days=days)

    def _create_other_company(self):
        return self.env["res.company"].create({"name": "Issue Test Company B"})

    def _create_issue(self, equipment, employee, issue_date=None, user=None, **vals):
        Issue = self.Issue.with_user(user) if user else self.Issue
        return Issue.create({
            "equipment_id": equipment.id,
            "employee_id": employee.id,
            "issue_date": issue_date or self.today,
            **vals,
        })

    def _issue(self, equipment, employee, issue_date=None):
        issue = self._create_issue(equipment, employee, issue_date)
        issue.action_issue()
        return issue

    def _open_issues(self, equipment):
        return self.Issue.search([("equipment_id", "=", equipment.id), ("state", "=", "issued")])
