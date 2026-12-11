from odoo import api, fields, models
from odoo.exceptions import UserError

ISSUE_MODEL = "maintenance.equipment.issue"
SYNC_FIELDS = frozenset({"employee_id", "equipment_assign_to"})
# context value for the addon's own equipment writes; compared by identity,
# so a client cannot send it over RPC like a plain flag
SKIP_ISSUE_SYNC = object()


class MaintenanceEquipment(models.Model):
    _inherit = "maintenance.equipment"

    issue_ids = fields.One2many(ISSUE_MODEL, "equipment_id", string="Issues")
    issue_count = fields.Integer("Issues Count", compute="_compute_issue_count")
    issue_status = fields.Selection(
        [("in_stock", "In Stock"), ("issued", "Issued")],
        compute="_compute_issue_status",
    )
    days_assigned = fields.Integer("Days Since Issue", compute="_compute_days_assigned")

    @api.depends("issue_ids")
    def _compute_issue_count(self):
        counts = dict(self.env[ISSUE_MODEL]._read_group(
            [("equipment_id", "in", self.ids)], ["equipment_id"], ["__count"],
        ))
        for equipment in self:
            equipment.issue_count = counts.get(equipment, 0)

    @api.depends("employee_id", "department_id")
    def _compute_issue_status(self):
        for equipment in self:
            held = equipment.employee_id or equipment.department_id
            equipment.issue_status = "issued" if held else "in_stock"

    @api.depends("employee_id", "issue_ids.state", "issue_ids.issue_date")
    def _compute_days_assigned(self):
        # counted from the open issue, not from assign_date: hr_maintenance
        # resets assign_date to today on every change of "Used By"
        for equipment in self:
            open_issue = equipment.sudo().issue_ids.filtered(lambda issue: issue.state == "issued")[:1]
            equipment.days_assigned = open_issue.days_issued

    @api.model_create_multi
    def create(self, vals_list):
        equipments = super().create(vals_list)
        if self.env.context.get("skip_issue_sync") is not SKIP_ISSUE_SYNC:
            equipments.filtered("employee_id")._sync_issue_history()
        return equipments

    def write(self, vals):
        if self.env.context.get("skip_issue_sync") is SKIP_ISSUE_SYNC or not SYNC_FIELDS & vals.keys():
            return super().write(vals)
        previous = {equipment.id: equipment.employee_id for equipment in self}
        result = super().write(vals)
        changed = self.filtered(lambda equipment: equipment.employee_id != previous[equipment.id])
        if changed:
            if "assign_date" not in vals:
                # hr_maintenance keeps the date of the previous holder when only
                # the employee changes; the new holder starts today
                changed.filtered("employee_id").write(
                    {"assign_date": fields.Date.context_today(self)}
                )
            changed._sync_issue_history()
        return result

    def _sync_issue_history(self):
        """Close the issued record of each equipment and open one for its
        current employee, so the history follows the standard fields."""
        today = fields.Date.context_today(self)
        # the history follows any change allowed on the equipment, also by
        # users who have no rights on issues (departure wizard, imports)
        issues = self.env[ISSUE_MODEL].sudo()
        open_issues = issues.search([("equipment_id", "in", self.ids), ("state", "=", "issued")])
        for issue in open_issues:
            issue.write({
                "state": "returned",
                "return_date": issue.equipment_id._issue_close_date(issue.issue_date, today),
            })
        # the partial unique index is checked on INSERT, before any pending update
        open_issues.flush_recordset(["state", "return_date"])
        # hr_maintenance leaves assign_date empty when the employee is given
        # on create; the equipment and its new issue must start on the same day
        undated = self.filtered(lambda equipment: equipment.employee_id and not equipment.assign_date)
        if undated:
            undated.with_context(skip_issue_sync=SKIP_ISSUE_SYNC).write({"assign_date": today})
        new_vals = [
            {
                "equipment_id": equipment.id,
                "employee_id": equipment.employee_id.id,
                # hr_maintenance accepts a future assign_date; an issue never starts after today
                "issue_date": min(equipment.assign_date, today),
                "state": "issued",
            }
            for equipment in self
            if equipment.employee_id
        ]
        if new_vals:
            issues.create(new_vals)

    def _issue_close_date(self, issue_date, today):
        self.ensure_one()
        end = today
        if self.employee_id and self.assign_date:
            end = min(today, self.assign_date)
        return max(end, issue_date)

    def action_open_issues(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Issues"),
            "res_model": ISSUE_MODEL,
            "view_mode": "list,kanban,form",
            "domain": [("equipment_id", "=", self.id)],
            "context": {"default_equipment_id": self.id},
        }

    def action_new_issue(self):
        self.ensure_one()
        if self.issue_status == "issued":
            raise UserError(self.env._(
                "%s is already issued. Return it before issuing it again.", self.display_name
            ))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Issue Equipment"),
            "res_model": ISSUE_MODEL,
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "current",
            "context": {"default_equipment_id": self.id},
        }

    def action_return_issue(self):
        self.ensure_one()
        issue = self.env[ISSUE_MODEL].search(
            [("equipment_id", "=", self.id), ("state", "=", "issued")], limit=1
        )
        if not issue:
            raise UserError(self.env._("%s has no issued record to return.", self.display_name))
        return issue.action_return()
