from . import models
from . import wizard


# Polymorphic res.users hook domains defined in campus_core and overridden by
# campus_employees. Kept in post_init_hook purely to upgrade legacy databases
# whose noupdate="1" ir.rule records still hold standalone literal domains.
_USER_HOOK_DOMAINS_BY_RULE = {
    'campus_core.rule_academic_staff_partner_write': "user._campus_partner_write_domain()",
    'campus_core.rule_academic_staff_partner_create': "user._campus_partner_create_domain()",
    'campus_core.rule_academic_staff_krs_standalone': "user._campus_academic_jurisdiction_domain('program_id')",
    'campus_core.rule_academic_staff_krs_line_standalone': "user._campus_academic_jurisdiction_domain('krs_id.program_id')",
    'campus_core.rule_academic_staff_khs_standalone': "user._campus_academic_jurisdiction_domain('student_id.program_id')",
    'campus_core.rule_academic_staff_khs_line_standalone': "user._campus_academic_jurisdiction_domain('khs_id.student_id.program_id')",
}


def post_init_hook(env):
    """Ensure campus_core's Academic Staff rules call the polymorphic res.users hooks."""
    for xmlid, domain_force in _USER_HOOK_DOMAINS_BY_RULE.items():
        rule = env.ref(xmlid, raise_if_not_found=False)
        if rule and rule.domain_force != domain_force:
            rule.sudo().write({'domain_force': domain_force})


def uninstall_hook(env):
    """No rule mutation needed on uninstall: res.users hooks live in campus_core."""
    return None
