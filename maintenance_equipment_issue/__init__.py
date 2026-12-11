from . import models


def post_init_hook(env):
    """Open an issued record for equipment that already has an employee,
    so the history is complete from the start."""
    equipments = env["maintenance.equipment"].with_context(active_test=False).search(
        [("employee_id", "!=", False)]
    )
    issued = env["maintenance.equipment.issue"].search([("state", "=", "issued")]).equipment_id
    (equipments - issued)._sync_issue_history()
