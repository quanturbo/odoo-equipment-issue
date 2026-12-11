from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date

from .maintenance_equipment import SKIP_ISSUE_SYNC

SEQUENCE_CODE = "maintenance.equipment.issue"
DEFAULT_NAME = "New"
TRACKED_STATES = ("issued", "returned")
# the act printed at handover shows these values
LOCKED_WHEN_ISSUED = frozenset({
    "name", "equipment_id", "employee_id", "department_id", "issue_date", "issued_by_id",
})
LOCKED_WHEN_RETURNED = LOCKED_WHEN_ISSUED | {"return_date", "state"}


class MaintenanceEquipmentIssue(models.Model):
    _name = "maintenance.equipment.issue"
    _description = "Equipment Issue"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "issue_date desc, id desc"
    _check_company_auto = True

    name = fields.Char("Reference", readonly=True, copy=False, default=DEFAULT_NAME)
    equipment_id = fields.Many2one(
        "maintenance.equipment",
        required=True,
        index=True,
        tracking=True,
        ondelete="restrict",
        check_company=True,
    )
    employee_id = fields.Many2one(
        "hr.employee",
        required=True,
        index=True,
        tracking=True,
        ondelete="restrict",
        check_company=True,
    )
    department_id = fields.Many2one(
        "hr.department",
        compute="_compute_department_id",
        store=True,
        readonly=False,
        check_company=True,
    )
    category_id = fields.Many2one(
        related="equipment_id.category_id", string="Category", store=True, index=True
    )
    equipment_model = fields.Char("Model", related="equipment_id.model", store=True)
    equipment_serial_no = fields.Char("Serial Number", related="equipment_id.serial_no")
    issue_date = fields.Date(required=True, default=fields.Date.context_today, tracking=True)
    return_date = fields.Date(copy=False, tracking=True)
    state = fields.Selection(
        [("draft", "Draft"), ("issued", "Issued"), ("returned", "Returned")],
        string="Status",
        default="draft",
        required=True,
        index=True,
        copy=False,
        tracking=True,
    )
    days_issued = fields.Integer("Days Since Issue", compute="_compute_days_issued")
    issued_by_id = fields.Many2one(
        "res.users", default=lambda self: self.env.user, tracking=True
    )
    company_id = fields.Many2one("res.company", compute="_compute_company_id", store=True)
    note = fields.Text("Notes")

    _equipment_open_issue_uniq = models.UniqueIndex(
        "(equipment_id) WHERE state = 'issued'",
        "This equipment is already issued. Return it before issuing it again.",
    )
    _return_after_issue = models.Constraint(
        "CHECK(return_date IS NULL OR return_date >= issue_date)",
        "The return date cannot be earlier than the issue date.",
    )
    _returned_has_return_date = models.Constraint(
        "CHECK(state != 'returned' OR return_date IS NOT NULL)",
        "A returned issue needs a return date.",
    )

    @api.depends("employee_id")
    def _compute_department_id(self):
        for issue in self:
            # an employee may keep a department of another company; the issue
            # then gets none rather than failing the company check
            issue.department_id = issue.employee_id.department_id.filtered(
                lambda dep: not dep.company_id or dep.company_id == issue.company_id
            )

    @api.depends("equipment_id", "employee_id")
    def _compute_company_id(self):
        # equipment may have no company while an employee always has one;
        # falling back keeps the company check on employee_id satisfiable.
        # Not following later company changes keeps the history in its company.
        for issue in self:
            issue.company_id = issue.equipment_id.company_id or issue.employee_id.company_id

    @api.depends("issue_date", "return_date", "state")
    def _compute_days_issued(self):
        today = fields.Date.context_today(self)
        for issue in self:
            if issue.state == "draft" or not issue.issue_date:
                issue.days_issued = 0
                continue
            end = issue._period_end() or today
            issue.days_issued = max((end - issue.issue_date).days, 0)

    def _period_end(self):
        """End (exclusive) of the period of the issue; False while it is open."""
        self.ensure_one()
        return self.return_date if self.state == "returned" else False

    @api.constrains("equipment_id", "state", "issue_date", "return_date")
    def _check_no_overlap(self):
        for issue in self.filtered(lambda rec: rec.state in TRACKED_STATES):
            issue._raise_if_overlap()

    def _raise_if_overlap(self):
        """Raise if another issued or returned record of the same equipment
        overlaps the half-open period [issue_date, end); no end means open."""
        self.ensure_one()
        end = self._period_end()
        domain = [
            ("id", "!=", self.id),
            ("equipment_id", "=", self.equipment_id.id),
            ("state", "in", TRACKED_STATES),
            "|", ("state", "=", "issued"), ("return_date", ">", self.issue_date),
        ]
        if end:
            domain.append(("issue_date", "<", end))
        # integrity check: it must see records hidden from the user by rules
        clash = self.sudo().search(domain, limit=1)
        if clash:
            raise clash._overlap_error()

    def _overlap_error(self):
        values = {
            "equipment": self.equipment_id.display_name,
            "employee": self.employee_id.name,
            "start": format_date(self.env, self.issue_date),
        }
        end = self._period_end()
        if end:
            return ValidationError(self.env._(
                "%(equipment)s is already issued to %(employee)s from %(start)s to %(end)s.",
                end=format_date(self.env, end),
                **values,
            ))
        return ValidationError(self.env._(
            "%(equipment)s is already issued to %(employee)s from %(start)s.", **values
        ))

    @api.model_create_multi
    def create(self, vals_list):
        # the status moves only in server code (buttons, equipment sync),
        # which runs as superuser; a client cannot fake env.su like a context key
        if not self.env.su:
            if any(vals.get("state", "draft") != "draft" for vals in vals_list):
                raise UserError(self.env._("A new issue starts as a draft. Use the Issue button to issue it."))
            # explicit, so a default_state key in the context cannot apply after this check
            for vals in vals_list:
                vals["state"] = "draft"
        for vals in vals_list:
            if vals.get("name", DEFAULT_NAME) == DEFAULT_NAME:
                vals["name"] = self.env["ir.sequence"].next_by_code(SEQUENCE_CODE) or DEFAULT_NAME
        return super().create(vals_list)

    def write(self, vals):
        if "state" in vals and not self.env.su:
            raise UserError(self.env._("The status changes only through the Issue and Return buttons."))
        self._check_locked_fields(vals)
        return super().write(vals)

    def _check_locked_fields(self, vals):
        changed = set(vals)
        states = set(self.mapped("state"))
        if "returned" in states and changed & LOCKED_WHEN_RETURNED:
            raise UserError(self.env._("A returned issue is history: only its notes can be changed."))
        if "issued" in states and changed & LOCKED_WHEN_ISSUED:
            raise UserError(self.env._(
                "The reference, equipment, employee, department, issue date and issuer of an issued "
                "record cannot be changed. Return the equipment and issue it again."
            ))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_not_draft(self):
        if any(issue.state != "draft" for issue in self):
            raise UserError(self.env._("Only draft issues can be deleted."))

    def action_issue(self):
        today = fields.Date.context_today(self)
        for issue in self:
            # before the overlap check: it runs as superuser and names other holders
            issue.check_access("write")
            if issue.state != "draft":
                raise UserError(self.env._("Only a draft can be issued."))
            if issue.issue_date > today:
                raise UserError(self.env._("The issue date cannot be in the future."))
            # checked before the write: the flush of the write would hit the
            # unique index first and hide this clearer message
            issue._raise_if_overlap()
            # sudo keeps the uid, so the chatter still names the user
            issue.sudo().write({
                "state": "issued",
                "issued_by_id": issue.issued_by_id.id or self.env.uid,
            })
            issue._sync_equipment_on_issue()
        return True

    def action_return(self):
        today = fields.Date.context_today(self)
        for issue in self:
            if issue.state != "issued":
                raise UserError(self.env._("Only issued equipment can be returned."))
            if issue.return_date and issue.return_date > today:
                raise UserError(self.env._("The return date cannot be in the future."))
            issue.check_access("write")
            issue.sudo().write({"state": "returned", "return_date": issue.return_date or today})
            # free the partial unique index before anything issues this equipment again
            issue.flush_recordset(["state", "return_date"])
            issue._sync_equipment_on_return()
        return True

    def _sync_equipment_on_issue(self):
        self.ensure_one()
        equipment = self.equipment_id.with_context(skip_issue_sync=SKIP_ISSUE_SYNC)
        if equipment.equipment_assign_to != "employee":
            # this write recomputes employee, department and assign date,
            # so the values below must be written after it
            equipment.write({"equipment_assign_to": "employee"})
        equipment.write({"employee_id": self.employee_id.id, "assign_date": self.issue_date})

    def _sync_equipment_on_return(self):
        self.ensure_one()
        equipment = self.equipment_id.with_context(skip_issue_sync=SKIP_ISSUE_SYNC)
        if equipment.employee_id == self.employee_id:
            equipment.write({"employee_id": False, "assign_date": False})
