from odoo import models, fields, api
from odoo.exceptions import ValidationError

class TraceStage(models.Model):
    _name = 'trace.stage'
    _description = 'Etapa de Trazabilidad'
    _order = 'sequence ASC'

    name = fields.Char(string='Nombre de la Etapa', required=True, help="Nombre único de la etapa.")
    sequence = fields.Integer(string='Orden', required=True, help="Define el orden de la etapa.")
    
    # Usuario responsable de la etapa.
    responsible_user_id = fields.Many2one(
        'res.users',
        string='Usuario Responsable',
        default=lambda self: self.env.user,
        help="Usuario asignado por defecto al entrar en esta etapa."
    )
    
    # Usuarios adicionales con acceso a la etapa.
    user_ids = fields.Many2many(
        'res.users',
        string='Usuarios Asignados',
        help="Usuarios adicionales que participan en esta etapa."
    )
    
    #active = fields.Boolean(default=True, help="Activa/desactiva la etapa.")

    _sql_constraints = [
        ('unique_name', 'unique(name)', 'El nombre de la etapa debe ser único.'),
        ('unique_sequence', 'unique(sequence)', 'La secuencia debe ser única entre etapas.')
    ]

    @api.constrains('sequence')
    def _check_sequence_positive(self):
        for record in self:
            if record.sequence < 0:
                raise ValidationError("La secuencia debe ser un número positivo.")