from . import models
from . import wizard


_STANDALONE_OPEN_DOMAIN = "[(1, '=', 1)]"
_BASE_PARTNER_DOMAIN = "[('is_student', '=', True)]"
_BASE_PARTNER_WRITE_DOMAIN = "['|', ('is_student', '=', True), ('id', '=', user.partner_id.id)]"

_BASE_DOMAINS_BY_RULE = {
    'campus_core.rule_academic_staff_partner_write': _BASE_PARTNER_WRITE_DOMAIN,
    'campus_core.rule_academic_staff_partner_create': _BASE_PARTNER_DOMAIN,
    'campus_core.rule_academic_staff_krs_standalone': _STANDALONE_OPEN_DOMAIN,
    'campus_core.rule_academic_staff_krs_line_standalone': _STANDALONE_OPEN_DOMAIN,
    'campus_core.rule_academic_staff_khs_standalone': _STANDALONE_OPEN_DOMAIN,
    'campus_core.rule_academic_staff_khs_line_standalone': _STANDALONE_OPEN_DOMAIN,
}
_JURISDICTION_DOMAINS_BY_RULE = {
    'campus_core.rule_academic_staff_partner_write': (
        "user.employee_ids._academic_partner_write_domain()"
    ),
    'campus_core.rule_academic_staff_partner_create': (
        "user.employee_ids._academic_partner_create_domain()"
    ),
    'campus_core.rule_academic_staff_krs_standalone': (
        "user.employee_ids._academic_jurisdiction_domain('program_id')"
    ),
    'campus_core.rule_academic_staff_krs_line_standalone': (
        "user.employee_ids._academic_jurisdiction_domain('krs_id.program_id')"
    ),
    'campus_core.rule_academic_staff_khs_standalone': (
        "user.employee_ids._academic_jurisdiction_domain('student_id.program_id')"
    ),
    'campus_core.rule_academic_staff_khs_line_standalone': (
        "user.employee_ids._academic_jurisdiction_domain('khs_id.student_id.program_id')"
    ),
}


def _apply_academic_staff_rule_domains(env, domain_map):
    """Update campus_core's Academic Staff rules and clear the rule cache."""
    updated = False
    for xmlid, domain_force in domain_map.items():
        rule = env.ref(xmlid, raise_if_not_found=False)
        if rule:
            rule.sudo().write({'domain_force': domain_force})
            updated = True
    if updated:
        env.registry.clear_cache('default')


def post_init_hook(env):
    """Narrow campus_core's Academic Staff rules to the officer's jurisdiction."""
    _apply_academic_staff_rule_domains(env, _JURISDICTION_DOMAINS_BY_RULE)


def uninstall_hook(env):
    """Restore campus_core's Academic Staff rules before removing hr.employee methods."""
    _apply_academic_staff_rule_domains(env, _BASE_DOMAINS_BY_RULE)
