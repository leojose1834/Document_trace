from odoo import models, fields, api
from odoo.exceptions import UserError

class TraceStageHistory(models.Model):
    @api.model
    def update_history_for_responsible(self, document, user, note=None, state=None):
        """
        Actualiza el historial de la etapa actual del documento solo si el usuario es responsable.
        """
        if document.state in ['done', 'cancelled']:
            raise UserError('No se puede editar el historial porque el documento está finalizado o cancelado.')
            history = self.search([
                ('document_id', '=', document.id),
                ('stage_id', '=', document.current_stage_id.id),
                ('responsible_id', '=', user.id),
                ('state', 'not in', ['cancelada', 'finalizada'])
            ], order='start_time desc', limit=1)
        if history:
            vals = {}
            if note is not None:
                vals['stage_notes'] = note
            if state is not None:
                vals['state'] = state
                raise UserError('¡El historial de etapa ha sido actualizado!')
            history.write(vals)
    @api.model
    def update_current_stage_history(self, document, note=None, state=None):
        """
        Actualiza el historial de la etapa actual del documento con la nota y el estado proporcionados.
        Solo el responsable o admin puede modificar.
        """
        user = self.env.user
        history = self.search([
            ('document_id', '=', document.id),
            ('stage_id', '=', document.current_stage_id.id),
            ('state', 'not in', ['cancelada', 'finalizada'])
        ], order='start_time desc', limit=1)
        if history:
            if user.has_group('base.group_system') or history.responsible_id == user:
                vals = {}
                if note is not None:
                    vals['stage_notes'] = note
                if state is not None:
                    vals['state'] = state
                history.write(vals)
            else:
                raise UserError('Solo el responsable de la etapa o un administrador pueden modificar el historial de la etapa actual.')
    def write(self, vals):
        user = self.env.user
        for rec in self:
            if not (user.has_group('base.group_system') or rec.responsible_id == user):
                raise UserError("Solo el responsable de la etapa o un administrador pueden editar el historial de la etapa.")
        return super().write(vals)
    stage_notes = fields.Text(
        string='Notas de la Etapa',
        help='Detalles o comentarios relevantes para esta etapa.'
    )
    can_edit_history = fields.Boolean(
        string='Puede editar historial',
        compute='_compute_can_edit_history',
        store=False
    )

    def _compute_can_edit_history(self):
        for rec in self:
            user = self.env.user
            rec.can_edit_history = user.has_group('base.group_system')
    _name = 'trace.stage.history'
    _description = 'Historial de Etapas'

    document_id = fields.Many2one('document.trace', string='Documento')
    stage_id = fields.Many2one('trace.stage', string='Etapa')
    responsible_id = fields.Many2one('res.users', string='Responsable')
    changed_on = fields.Datetime(string='Fecha de Cambio', default=fields.Datetime.now)

    start_time = fields.Datetime(string='Inicio', default=fields.Datetime.now)
    end_time = fields.Datetime(string='Fin')
    duration = fields.Float(string='Duración (horas)', compute='_compute_duration', store=True)

    state = fields.Selection([
        ('pendiente', 'Pendiente'),
        ('en_proceso', 'En Proceso'),
    ], string='Estado', default='en_proceso')

    @api.depends('start_time', 'end_time')
    def _compute_duration(self):
        for record in self:
            if record.start_time and record.end_time:
                delta = record.end_time - record.start_time
                record.duration = delta.total_seconds() / 3600.0
            else:
                record.duration = 0.0

    @api.model
    def create(self, vals):
        return super().create(vals)

    def actualizar_historial(self):
        # Actualiza los campos de la etapa actual
        self.write({
            'stage_notes': self.stage_notes,
            'state': self.state,
        })
        # Mostrar mensaje de confirmación
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Historial actualizado',
                'message': 'La información de la etapa ha sido actualizada.',
                'type': 'success',
                'sticky': False,
            }
        }