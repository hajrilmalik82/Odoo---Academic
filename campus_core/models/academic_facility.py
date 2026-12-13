from odoo import api, fields, models
from odoo.exceptions import ValidationError


class CampusBuilding(models.Model):
    _name = 'campus.building'
    _description = 'Campus Building'
    _order = 'name'

    _check_code_unique = models.UniqueIndex(
        "(upper(code)) WHERE code IS NOT NULL AND code <> ''",
        "Building code must be unique!",
    )

    name = fields.Char(string='Name', required=True)
    code = fields.Char(string='Code', copy=False)
    location = fields.Char(string='Location', required=True, help="Example: Campus A Sudirman")

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        default = default or {}
        if 'name' in default:
            return vals_list
        taken = {row['name'] for row in self.sudo().search_read([], ['name'])}
        for record, vals in zip(self, vals_list, strict=True):
            candidate = self.env._("%s (Copy)") % record.name
            counter = 2
            while candidate in taken:
                candidate = self.env._("%(name)s (Copy %(num)s)", name=record.name, num=counter)
                counter += 1
            taken.add(candidate)
            vals['name'] = candidate
        return vals_list


class CampusRoom(models.Model):
    _name = 'campus.room'
    _description = 'Campus Room'
    _order = 'name'

    _check_name_building_unique = models.Constraint(
        'UNIQUE (name, building_id)',
        "Room name must be unique within the same building!",
    )

    name = fields.Char(string='Name', required=True)
    building_id = fields.Many2one('campus.building', string='Building', required=True, ondelete='restrict', index=True)
    capacity = fields.Integer(string='Capacity', required=True)
    room_type = fields.Selection([
        ('theory', 'Theory'),
        ('lab', 'Laboratory')
    ], string='Room Type', required=True, default='theory')

    @api.constrains('capacity')
    def _check_capacity(self):
        for record in self:
            if record.capacity <= 0:
                raise ValidationError(self.env._("Room capacity must be greater than zero."))
        saved = self.filtered(lambda r: isinstance(r.id, int))
        if not saved:
            return
        schedules = self.env['academic.class.schedule'].sudo().search([
            ('room_id', 'in', saved.ids),
            ('class_id.academic_year_id.active', '=', True),
        ])
        if schedules:
            schedules._lock_for_enrolment()
            counts = schedules._enrolled_counts()
            for schedule in schedules:
                enrolled = counts.get(schedule.id, 0)
                if enrolled and schedule.room_id.capacity < enrolled:
                    raise ValidationError(self.env._(
                        "Cannot lower capacity of room '%(room)s' to %(capacity)s: schedule "
                        "'%(schedule)s' already has %(enrolled)s enrolled student(s)."
                    ) % {
                        'room': schedule.room_id.display_name,
                        'capacity': schedule.room_id.capacity,
                        'schedule': schedule.display_name,
                        'enrolled': enrolled,
                    })

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        default = default or {}
        if 'name' in default:
            return vals_list
        building_ids = {vals.get('building_id') or rec.building_id.id for rec, vals in zip(self, vals_list, strict=True)}
        existing_by_building = {}
        for row in self.sudo().search_read([('building_id', 'in', list(building_ids))], ['building_id', 'name']):
            existing_by_building.setdefault(row['building_id'][0], set()).add(row['name'])
        for record, vals in zip(self, vals_list, strict=True):
            b_id = vals.get('building_id') or record.building_id.id
            taken = existing_by_building.setdefault(b_id, set())
            candidate = self.env._("%s (Copy)") % record.name
            counter = 2
            while candidate in taken:
                candidate = self.env._("%(name)s (Copy %(num)s)", name=record.name, num=counter)
                counter += 1
            taken.add(candidate)
            vals['name'] = candidate
        return vals_list
