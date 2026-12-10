from odoo import api, models
from odoo.tools import SQL


def _lock_and_touch_rows(env, model_name, raw_ids):
    """Lock rows in deterministic PK order and touch ``write_date`` under REPEATABLE READ.

    Acquiring ``FOR NO KEY UPDATE`` in ascending primary-key order avoids
    deadlocks, while touching ``write_date`` forces PostgreSQL's REPEATABLE
    READ isolation to raise a 40001 serialization conflict on concurrent races
    so Odoo retries the transaction on a fresh snapshot.
    """
    ordered_ids = tuple(sorted(set(raw_ids)))
    if not ordered_ids:
        return
    target_model = env[model_name]
    target_model.flush_model(['write_date'])
    env.cr.execute(SQL(
        "SELECT id FROM %s WHERE id IN %s ORDER BY id FOR NO KEY UPDATE",
        SQL.identifier(target_model._table), ordered_ids,
    ))
    env.cr.execute(SQL(
        "UPDATE %s SET write_date = write_date WHERE id IN %s",
        SQL.identifier(target_model._table), ordered_ids,
    ))


class CampusSearchPanelGroupDomainMixin(models.AbstractModel):
    """Work around an Odoo 19 crash in the search panel.

    addons/web/models/models.py:1929 does
    ``AND([extra_domain, kwargs.get('group_domain', [])])`` on the many2one
    branch. The ``[]`` default only applies when the key is absent, so a client
    that sends ``group_domain: null`` reaches ``AND()`` with ``None`` and trips
    its assertion. Only a searchpanel field that is many2one, select="multi"
    and grouped can produce that, which in this codebase is academic.subject
    and campus.admission.

    The override lived in both of those models as two identical copies, with
    nothing tracking that they were one workaround rather than two decisions.
    Before that it was patched onto the 'base' abstract model, which applied it
    to every model in the database.

    Observed on Odoo 19.0 (addons/web/models/models.py:1929). Remove this mixin
    and its two _inherit entries once that is fixed upstream; a search panel on
    either model will say immediately if the fix has landed.
    """

    _name = 'campus.searchpanel.group.domain.mixin'
    _description = 'Search Panel group_domain Workaround'

    @api.model
    def search_panel_select_multi_range(self, field_name, **kwargs):
        if kwargs.get('group_domain') is None:
            kwargs['group_domain'] = []
        return super().search_panel_select_multi_range(field_name, **kwargs)
