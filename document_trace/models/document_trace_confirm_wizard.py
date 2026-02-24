from odoo import models, fields

class DocumentTraceConfirmWizard(models.TransientModel):
    _name = 'document.trace.confirm.wizard'
    _description = 'Confirmación de avance de etapa'

    document_id = fields.Many2one('document.trace', string='Documento')

    def confirm_advance(self):
        self.document_id.advance_to_next_stage()
