from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class AcademicCreditLimit(models.Model):
    """How many credits a student may take, by CGPA band.

    This used to be an if/elif ladder inside academic.krs with the thresholds
    and the credit caps written as literals, so changing campus policy meant
    changing code and redeploying. It is ordinary master data: registrars adjust
    it, often between terms.

    Bands are read highest first and the first one the student's CGPA reaches
    wins, so a band at 0.0 acts as the floor for everyone else.
    """

    _name = 'academic.credit.limit'
    _description = 'Credit Limit by CGPA'
    # Highest threshold first, because the lookup takes the first band the
    # CGPA reaches; id last so the result never depends on row order.
    _order = 'min_cgpa desc, id desc'

    _unique_band = models.Constraint(
        'UNIQUE (min_cgpa)',
        "Only one credit limit band may start at a given CGPA.",
    )

    min_cgpa = fields.Float(
        string='Minimum CGPA', digits=(5, 2), required=True,
        help="Lowest CGPA that qualifies for this credit limit.",
    )
    max_credits = fields.Integer(
        string='Maximum Credits (SKS)', required=True,
        help="Most credits a student in this band may register in one term.",
    )

    @api.depends('min_cgpa', 'max_credits')
    @api.depends_context('lang')
    def _compute_display_name(self):
        for record in self:
            record.display_name = self.env._("CGPA %(cgpa).2f and above: %(credits)s SKS") % {
                'cgpa': record.min_cgpa,
                'credits': record.max_credits,
            }

    @api.constrains('min_cgpa', 'max_credits')
    def _check_values(self):
        for record in self:
            if record.min_cgpa < 0 or record.min_cgpa > 4:
                raise ValidationError(self.env._("Minimum CGPA must be between 0.00 and 4.00."))
            if record.max_credits <= 0:
                raise ValidationError(self.env._("Maximum credits must be greater than zero."))

    @api.model
    def _get_max_credits(self, cgpa, bands=None):
        """Credit cap for a CGPA, or None when no band is configured."""
        value = cgpa or 0.0
        if bands is None:
            bands = self.search([], order='min_cgpa desc, id desc')
        for band in bands:
            if float_compare(value, band.min_cgpa, precision_digits=2) >= 0:
                return band.max_credits
        return None
        return None
