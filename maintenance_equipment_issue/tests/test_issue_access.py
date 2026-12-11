from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import ACT_REPORT_XMLID, EquipmentIssueCommon


@tagged("post_install", "-at_install")
class TestIssueAccess(EquipmentIssueCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.equipments = cls.equipment_laptop | cls.equipment_drill

    def _render_act(self, issue, user):
        html, _report_type = self.env["ir.actions.report"].with_user(user)._render_qweb_html(
            ACT_REPORT_XMLID, issue.ids
        )
        return html.decode()

    def test_plain_user_reads_only_own_issues(self):
        own = self._issue(self.equipment_laptop, self.employee_with_user)
        self._issue(self.equipment_drill, self.employee_other)

        visible = self.Issue.with_user(self.user_employee).search([("equipment_id", "in", self.equipments.ids)])
        self.assertEqual(visible, own)

    def test_plain_user_cannot_read_other_issue(self):
        other = self._issue(self.equipment_drill, self.employee_other)
        with self.assertRaises(AccessError):
            other.with_user(self.user_employee).read(["name"])

    def test_plain_user_cannot_create_issue(self):
        with self.assertRaises(AccessError):
            self._create_issue(self.equipment_laptop, self.employee_with_user, user=self.user_employee)

    def test_plain_user_cannot_write_own_issue(self):
        own = self._create_issue(self.equipment_laptop, self.employee_with_user)
        with self.assertRaises(AccessError):
            own.with_user(self.user_employee).write({"note": "Charger included"})

    def test_plain_user_cannot_return_own_issue(self):
        own = self._issue(self.equipment_laptop, self.employee_with_user)
        with self.assertRaises(AccessError):
            own.with_user(self.user_employee).action_return()

    def test_plain_user_issue_refused_before_overlap_check(self):
        self._issue(self.equipment_laptop, self.employee_other)
        own = self._create_issue(self.equipment_laptop, self.employee_with_user)
        # an overlap message would name the current holder of the equipment
        with self.assertRaises(AccessError):
            own.with_user(self.user_employee).action_issue()

    def test_plain_user_cannot_delete_own_issue(self):
        own = self._create_issue(self.equipment_laptop, self.employee_with_user)
        with self.assertRaises(AccessError):
            own.with_user(self.user_employee).unlink()

    def test_manager_reads_all_issues(self):
        issues = self._issue(self.equipment_laptop, self.employee_with_user)
        issues |= self._issue(self.equipment_drill, self.employee_other)

        visible = self.Issue.with_user(self.user_manager).search([("equipment_id", "in", self.equipments.ids)])
        self.assertEqual(visible, issues)

    def test_manager_issues_and_returns(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other, user=self.user_manager)
        issue.action_issue()
        self.assertEqual(self.equipment_laptop.employee_id, self.employee_other)

        issue.action_return()
        self.assertEqual(issue.state, "returned")
        self.assertFalse(self.equipment_laptop.employee_id)

    def test_manager_edits_and_deletes_draft(self):
        issue = self._create_issue(self.equipment_laptop, self.employee_other, user=self.user_manager)
        issue.write({"note": "Charger included"})
        self.assertEqual(issue.note, "Charger included")

        issue.unlink()
        self.assertFalse(issue.exists())

    def test_act_renders_for_manager(self):
        issue = self._issue(self.equipment_laptop, self.employee_other)
        html = self._render_act(issue, self.user_manager)

        self.assertIn(issue.name, html)
        self.assertIn(self.employee_other.name, html)
        self.assertIn(self.equipment_laptop.serial_no, html)

    def test_act_renders_for_employee_own_issue(self):
        issue = self._issue(self.equipment_laptop, self.employee_with_user)
        html = self._render_act(issue, self.user_employee)

        self.assertIn(issue.name, html)
        self.assertIn(self.employee_with_user.name, html)
        self.assertIn(self.equipment_laptop.serial_no, html)
