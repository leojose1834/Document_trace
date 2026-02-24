from csv import writer
from email.mime import text
from operator import index
from turtle import width
from odoo import models, fields, api
from odoo.exceptions import UserError
import logging
import base64
import io

try:
    # Prefer modern pypdf
    from pypdf import PdfReader, PdfWriter
except Exception:  # pragma: no cover - fallback for environments without pypdf
    try:
        from PyPDF2 import PdfReader, PdfWriter
    except Exception:
        PdfReader = None
        PdfWriter = None

try:
    from reportlab.pdfgen import canvas
    from reportlab.lib.units import mm
    from reportlab.lib.colors import Color, red
except Exception:
    canvas = None
    mm = None
    red = None

_logger = logging.getLogger(__name__)

class DocumentTrace(models.Model):
    invoice_number = fields.Char(
        string='Número de Factura o Guía de despacho',
        help='Número de factura asociado cuando el documento llega a la etapa de facturación'
    )

    commercial_document_pdf = fields.Binary(
        string='Documento Comercial (PDF)',
        help='Adjunta el documento comercial en formato PDF.'
    )
    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        user = self.env.user
        Stage = self.env['trace.stage']
        first_stage = Stage.search([], order='sequence asc', limit=1)

        # Precargar tipo de documento y estado
        res['document_type'] = 'cotizacion'
        res['state'] = 'in_progress'

        # Precargar responsable solo si el usuario es responsable de la primera etapa
        if first_stage and user in first_stage.user_ids:
            res['responsible'] = user.id
            res['can_edit_form'] = True
        elif user.has_group('base.group_system'):
            res['can_edit_form'] = True
        else:
            res['can_edit_form'] = False
        return res
    can_edit_form = fields.Boolean(
        string='Puede editar formulario',
        compute='_compute_can_edit_form',
        store=False
    )

    def _compute_can_edit_form(self):
        user = self.env.user
        for rec in self:
            rec.can_edit_form = rec.responsible == user or user.has_group('base.group_system')
    _name = 'document.trace'
    _inherit = ['mail.thread']
    _description = 'Documento Comercial'
    _order = 'date desc'

    name = fields.Char(
        string='Referencia',
        required=True,
        help='Código o título del documento'
    )

    state = fields.Selection(
        [
            ('draft', 'Pendiente'),
            ('in_progress', 'En Proceso'),
            ('done', 'Finalizado'),
            ('cancelled', 'Cancelado')
        ],
        string='Estado',
        default='draft',
        required=True
    )

    document_type = fields.Selection(
        selection=[
            ('cotizacion', 'Cotización'),
            ('pedido', 'Pedido'),
            ('factura', 'Factura'),
            ('guia', 'Guía de Despacho'),
        ],
        string='Tipo de Documento',
        required=True,
        help='Define el tipo comercial del documento'
    )

    date = fields.Date(
        string='Fecha Inicio',
        default=fields.Date.today,
        help='Fecha en que se creó o se recibió el documento'
    )

    trace_start_time = fields.Datetime(
        string='Inicio de Trazabilidad',
        help='Fecha y hora en que comenzó el proceso de trazabilidad.'
    )

    trace_end_time = fields.Datetime(
        string='Fin de Trazabilidad',
        help='Fecha y hora en que finalizó el proceso completo.'
    )

    responsible = fields.Many2one(
        'res.users',
        string='Responsable',
        domain="[('id', 'in', available_responsible_ids)]",
        help='Usuario responsable del documento'
    )

    available_responsible_ids = fields.Many2many(
        'res.users',
        compute='_compute_available_responsible_ids',
        string='Usuarios disponibles para etapa inicial',
        store=False
    )

    @api.depends('current_stage_id')
    def _compute_available_responsible_ids(self):
        Stage = self.env['trace.stage']
        first_stage = Stage.search([], order='sequence asc', limit=1)
        for record in self:
            if first_stage:
                record.available_responsible_ids = first_stage.user_ids
            else:
                record.available_responsible_ids = False

    notes = fields.Text(
        string='Notas',
        help='Comentarios adicionales o detalles relevantes'
    )

    current_stage_id = fields.Many2one(
        'trace.stage',
        string='Etapa Actual',
        help='Etapa actual del documento en el flujo de trabajo',
        readonly=True
    )

    stage_history_ids = fields.One2many(
        'trace.stage.history',
        'document_id',
        string='Historial de Etapas',
        help='Historial de transiciones entre etapas'
    )

    can_advance_stage = fields.Boolean(
        string='Puede finalizar etapa',
        compute='_compute_can_advance_stage',
        store=False
    )

    def _compute_can_advance_stage(self):
        for rec in self:
            rec.can_advance_stage = rec._origin and rec._origin.id is not None

    @api.onchange('responsible')
    def _onchange_responsible_set_stage(self):
        if self.responsible:
            Stage = self.env['trace.stage']
            user_stages = Stage.search([
                ('user_ids', 'in', self.responsible.id)
            ], order='sequence asc', limit=1)

            if user_stages:
                self.current_stage_id = user_stages.id
            else:
                self.current_stage_id = False

    @api.model
    def create(self, vals):
        # Validar duplicidad de referencia y tipo de documento
        referencia = vals.get('name')
        tipo_documento = vals.get('document_type')
        if referencia and tipo_documento:
            existe = self.search_count([
                ('name', '=', referencia),
                ('document_type', '=', tipo_documento)
            ])
            if existe:
                raise UserError(f"Ya existe un documento con número '{referencia}' y tipo '{tipo_documento}'. No se puede crear la trazabilidad.")

        vals['trace_start_time'] = fields.Datetime.now()

        Stage = self.env['trace.stage']
        History = self.env['trace.stage.history']

        # Buscar la primera etapa por orden
        first_stage = Stage.search([], order='sequence asc', limit=1)
        # Validar que el usuario actual sea responsable de la etapa 1 o admin
        user = self.env.user
        puede_crear = False
        if user.has_group('base.group_system'):
            puede_crear = True
        elif first_stage and user in first_stage.user_ids:
            puede_crear = True
        if not puede_crear:
            raise UserError("Solo los responsables de la etapa inicial o administradores pueden crear trazabilidad.")

        if not vals.get('current_stage_id'):
            if first_stage:
                vals['current_stage_id'] = first_stage.id

                # Asignar responsable si no está definido
                if not vals.get('responsible'):
                    assigned_users = first_stage.user_ids
                    if assigned_users:
                        if len(assigned_users) == 1:
                            vals['responsible'] = assigned_users[0].id
                        else:
                            # Si hay varios, dejar el campo vacío y notificar
                            vals['responsible'] = False
                    elif first_stage.default_user_id:
                        vals['responsible'] = first_stage.default_user_id.id

        # Estado inicial
        if not vals.get('state'):
            vals['state'] = 'draft'

        # Validar que el responsable esté definido
        if not vals.get('responsible'):
            raise UserError("No se puede crear la trazabilidad sin un responsable asignado. Selecciona un responsable antes de continuar.")

        # Crear el registro
        record = super().create(vals)

        # Registrar historial de etapa
        if record.current_stage_id:
            History.create({
                'document_id': record.id,
                'stage_id': record.current_stage_id.id,
                'responsible_id': record.responsible.id if record.responsible else False,
                'changed_on': fields.Datetime.now(),
                # ...existing code...
            })

            # Mensaje de sistema
            message = f"Etapa inicial asignada: <b>{record.current_stage_id.name}</b>."
            if record.responsible:
                message += f" Responsable: <b>{record.responsible.name}</b>."
            else:
                message += " <i>Responsable no asignado. Seleccione uno de los usuarios disponibles.</i>"

            record.message_post(
                body=message,
                subtype_xmlid='mail.mt_comment',
            )

        return record

    def advance_to_next_stage(self):
        # NOTA: La variable 'Channel' no es necesaria si usamos _get_chat, pero la dejamos para claridad.
        Channel = self.env['discuss.channel']

        for record in self:
            # Solo el responsable (o un admin) puede avanzar la etapa.
            if record.responsible != self.env.user and not self.env.user.has_group('base.group_system'):
                raise UserError("Usted no es el responsable de esta etapa.")
            if record.state in ['done', 'cancelled']:
                raise UserError("Este documento ya está finalizado o cancelado.")

            current_stage = record.current_stage_id
            previous_responsible = record.responsible
            previous_partner = previous_responsible.partner_id if previous_responsible else False

            last_history = self.env['trace.stage.history'].search([
                ('document_id', '=', record.id),
                ('stage_id', '=', current_stage.id),
                ('end_time', '=', False)
            ], order='start_time DESC', limit=1)

            if last_history:
                last_history.end_time = fields.Datetime.now()
                last_history.state = 'en_proceso'  # o 'pendiente', según lógica de negocio

            # Estampar PDF (si existe) indicando que la etapa actual fue aprobada, en el pie
            if record.commercial_document_pdf:
                try:
                    # calcular índice de sello (línea) según cuántas etapas ya finalizaron
                    completed_count = self.env['trace.stage.history'].search_count([
                        ('document_id', '=', record.id),
                        ('end_time', '!=', False),
                    ])
                    stamp_index = max(0, completed_count - 1)
                    # fecha y hora en zona horaria del usuario usando el fin de la etapa
                    approved_dt = last_history.end_time if last_history else fields.Datetime.now()
                    ts = fields.Datetime.context_timestamp(record, approved_dt)
                    dt_str = ts.strftime('%Y-%m-%d %H:%M') if ts else approved_dt
                    resp_name = previous_responsible.name if previous_responsible else self.env.user.name
                    stamp_text = (
                        f"Etapa: {current_stage.name} | APROBADO | {dt_str} | Responsable: {resp_name}"
                    )
                    stamped_b64 = record._stamp_pdf_footer(record.commercial_document_pdf, stamp_text, stamp_index)
                    if stamped_b64:
                        record.commercial_document_pdf = stamped_b64
                except Exception as e:
                    _logger.exception("Error al estampar el PDF del documento %s: %s", record.name, e)
                    raise UserError("No se pudo estampar el PDF adjunto. Contacte al administrador.")

            next_stage = self.env['trace.stage'].search([
                ('sequence', '>', current_stage.sequence)
            ], order='sequence ASC', limit=1)

            if next_stage:
                # --- Lógica de asignación de responsable ---
                new_responsible = None
                # Lógica especial para la etapa "Facturación"
                if next_stage.name == 'Facturación':
                    # Buscar la etapa "Análisis Comercial"
                    stage1 = self.env['trace.stage'].search([('name', '=', 'Análisis Comercial')], limit=1)
                    if stage1:
                        # Buscar en el historial quién fue el responsable de esa etapa para este documento
                        history_stage1 = self.env['trace.stage.history'].search([
                            ('document_id', '=', record.id),
                            ('stage_id', '=', stage1.id),
                        ], order='start_time asc', limit=1)
                        
                        if history_stage1 and history_stage1.responsible_id:
                            new_responsible = history_stage1.responsible_id
                
                # Si no se asignó un responsable por la lógica especial, usar la lógica estándar
                if not new_responsible:
                    if next_stage.user_ids:
                        new_responsible = next_stage.user_ids[0]
                    elif next_stage.default_user_id:
                        new_responsible = next_stage.default_user_id
                
                # Si después de toda la lógica, no hay responsable, lanzar un error
                if not new_responsible:
                    if next_stage.name == 'Facturación':
                        raise UserError(f"No se pudo determinar el responsable de la etapa 'Análisis comercial' para asignarlo a '{next_stage.name}'. Además, la etapa '{next_stage.name}' no tiene un responsable por defecto configurado.")
                    else:
                        raise UserError(f"La etapa '{next_stage.name}' no tiene responsable asignado. Configure al menos un usuario en la etapa.")

                new_partner = new_responsible.partner_id if new_responsible else False

                record.current_stage_id = next_stage
                record.responsible = new_responsible

                self.env['trace.stage.history'].create({
                    'document_id': record.id,
                    'stage_id': next_stage.id,
                    'responsible_id': new_responsible.id,
                    'start_time': fields.Datetime.now(),
                    'changed_on': fields.Datetime.now(),
                    'state': 'en_proceso',
                    # ...existing code...
                })

                _logger.info("Responsable asignado: %s", record.responsible.name)

                # --- Mensaje entre responsable anterior y nuevo responsable ---
                # Usar el método _get_chat para obtener o crear el canal, simplificando la lógica.
                if previous_partner and new_partner:
                    _logger.info("Responsable anterior: %s (ID usuario: %s, ID partner: %s)", previous_responsible.name, previous_responsible.id, previous_partner.id)
                    _logger.info("Nuevo responsable: %s (ID usuario: %s, ID partner: %s)", new_responsible.name, new_responsible.id, new_partner.id)

                    # Subscribir el documento al nuevo responsable
                    record.message_subscribe(partner_ids=[new_partner.id])
                    
                    # Usamos channel_get para obtener el canal de chat de 1-a-1.
                    # Este método crea el canal si no existe, o lo devuelve si ya lo hizo.
                    # Se usa con el usuario anterior para mantener la conversación en contexto.
                    channel_info = self.env['discuss.channel'].with_user(previous_responsible).channel_get(partners_to=[new_partner.id])
                    channel = self.env['discuss.channel'].browse(channel_info['id'])

                    _logger.info("Canal privado obtenido o creado entre %s y %s", previous_partner.name, new_partner.name)

                    if channel:
                        channel.message_post(
                            body=(
                                f"Hola {new_responsible.name}, el documento **{record.name}** "
                                f"avanzó a la etapa **{next_stage.name}**. Por favor, revisa y continúa el proceso."
                            ),
                            author_id=previous_partner.id,
                            message_type='comment',
                            subtype_xmlid='mail.mt_comment',
                        )

                    _logger.info("Mensaje enviado al canal privado entre %s y %s", previous_partner.name, new_partner.name)
                else:
                    _logger.warning("No se pudo enviar mensaje al chat: el responsable anterior o el nuevo responsable no tienen un partner_id asignado.")
                # --- Fin del mensaje ---

                record.write({
                    'responsible': new_responsible.id,
                    'current_stage_id': next_stage.id,
                    'state': 'in_progress',
                })

                _logger.info("Documento %s avanzado a etapa '%s' con responsable '%s'",
                                 record.name, next_stage.name, new_responsible.name)

            else:
                # No hay más etapas, el proceso ha finalizado.
                record.write({
                    'state': 'done',
                    'trace_end_time': fields.Datetime.now()
                })
                record.message_post(body="La trazabilidad de este documento ha finalizado.")

    def confirm_stage_advance(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Confirmar avance de etapa',
            'res_model': 'document.trace.confirm.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_document_id': self.id}
        }

    # ---------------------------------------------------------------
    # Utilidad: Estampar PDF adjunto con texto de aprobación de etapa
    # ---------------------------------------------------------------
    def _stamp_pdf(self, pdf_b64, text):
        """
        Aplica un sello de texto sobre la PRIMERA página del PDF.

        :param pdf_b64: bytes/str base64 del PDF original (Binary de Odoo)
        :param text: texto a estampar
        :return: bytes base64 del PDF estampado (o None si no se pudo)
        """
        if not (PdfReader and PdfWriter and canvas):
            raise UserError(
                "Faltan dependencias para estampar PDF. Instale 'pypdf' o 'PyPDF2' y 'reportlab'."
            )

        # Decodificar base64 a bytes
        if isinstance(pdf_b64, str):
            original_bytes = base64.b64decode(pdf_b64)
        else:
            original_bytes = base64.b64decode(pdf_b64)

        reader = PdfReader(io.BytesIO(original_bytes))
        writer = PdfWriter()

        if not reader.pages:
            return pdf_b64

        # Obtener tamaño de la primera página
        first_page = reader.pages[0]
        try:
            width = float(first_page.mediabox.width)
            height = float(first_page.mediabox.height)
        except Exception:
            # Fallback a tamaño A4 en puntos
            width = 595.28
            height = 841.89

    # Crear overlay con reportlab
        overlay_stream = io.BytesIO()
        c = canvas.Canvas(overlay_stream, pagesize=(width, height))
    # Diseño del sello: rojo, diagonal, centrado
        try:
            c.saveState()
            # Color y fuente
            c.setFillColor(red if red else Color(1, 0, 0))
            c.setFont("Helvetica-Bold", 16)
            # Posicionar y rotar en diagonal
            c.translate(width * 0.7, height * 0.1)
            c.rotate(25)
            c.drawString(0, 0, text)
        finally:
            c.restoreState()
            c.showPage()
            c.save()

        overlay_stream.seek(0)
        overlay_pdf = PdfReader(overlay_stream)
        overlay_page = overlay_pdf.pages[0]

        # Mezclar overlay solo en la primera página; copiar el resto
        for i, page in enumerate(reader.pages):
            page_to_add = page
            if i == 0:
                try:
                    page_to_add.merge_page(overlay_page)  # pypdf/PyPDF2
                except Exception:
                    # Compatibilidad con versiones antiguas
                    page_to_add.mergePage(overlay_page)
            writer.add_page(page_to_add)

        out = io.BytesIO()
        writer.write(out)
        out.seek(0)
        stamped_bytes = out.getvalue()
        return base64.b64encode(stamped_bytes)

    def _stamp_pdf_footer(self, pdf_b64, text, index=0):
        """
        Dibuja un sello de texto pequeño en el margen inferior (pie de página),
        apilando cada sello por índice (0 para el primero, 1 el siguiente, etc.).

        :param pdf_b64: PDF en base64
        :param text: texto del sello (una línea)
        :param index: índice de sello para apilado vertical
        :return: PDF base64 estampado
        """
        if not (PdfReader and PdfWriter and canvas):
            raise UserError(
                "Faltan dependencias para estampar PDF. Instale 'pypdf' o 'PyPDF2' y 'reportlab'."
            )

        original_bytes = base64.b64decode(pdf_b64)
        reader = PdfReader(io.BytesIO(original_bytes))
        writer = PdfWriter()

        if not reader.pages:
            return pdf_b64

        first_page = reader.pages[0]
        try:
            width = float(first_page.mediabox.width)
            height = float(first_page.mediabox.height)
        except Exception:
            width = 595.28
            height = 841.89

        # Nuevo formato de sello cuadrado y recuadro naranja
        left_margin = 10  # margen izquierdo reducido
        espacio_entre_sellos = 14  # medio centímetro (1 cm ≈ 28 puntos)
        box_height = 60
        # Parsear el texto para extraer los datos
        parts = text.split('|')
        etapa = ""
        aprobado = "APROBADO"
        fecha = ""
        responsable = ""
        for p in parts:
            p = p.strip()
            if p.startswith("Etapa:"):
                etapa = p.replace("Etapa:", "").strip()
            elif p == "APROBADO":
                aprobado = p
            elif p.startswith("Responsable:"):
                responsable = p.replace("Responsable:", "").strip()
            else:
                fecha = p

        # Calcular el ancho máximo del texto
        overlay_stream_tmp = io.BytesIO()
        c_tmp = canvas.Canvas(overlay_stream_tmp)
        max_width = max(
            c_tmp.stringWidth(aprobado, "Helvetica-Bold", 13),
            c_tmp.stringWidth(etapa, "Helvetica", 11),
            c_tmp.stringWidth(fecha, "Helvetica", 10),
            c_tmp.stringWidth(responsable, "Helvetica", 10)
        )
        box_width = max_width + 40  # margen extra para el recuadro
        x = left_margin + index * (box_width + espacio_entre_sellos)
        y = 5  # 5 puntos desde el borde inferior

        # Parsear el texto para extraer los datos
        # Esperado: "Etapa: Análisis Comercial | APROBADO | 2025-08-27 23:04 | Responsable: Kelly Fuentes"
        parts = text.split('|')
        etapa = ""
        aprobado = "APROBADO"
        fecha = ""
        responsable = ""
        for p in parts:
            p = p.strip()
            if p.startswith("Etapa:"):
                etapa = p.replace("Etapa:", "").strip()
            elif p == "APROBADO":
                aprobado = p
            elif p.startswith("Responsable:"):
                responsable = p.replace("Responsable:", "").strip()
            else:
                fecha = p

        overlay_stream = io.BytesIO()
        c = canvas.Canvas(overlay_stream, pagesize=(width, height))
        try:
            c.saveState()
            # Dibujar recuadro naranja
            c.setFillColor(Color(1, 0.5, 0))  # naranja
            c.roundRect(x, y, box_width, box_height, 8, fill=1, stroke=0)
            # Texto centrado en el recuadro
            c.setFillColor(Color(1, 1, 1))  # blanco para contraste
            c.setFont("Helvetica-Bold", 13)
            c.drawCentredString(x + box_width/2, y + box_height - 18, aprobado)
            c.setFont("Helvetica", 11)
            c.drawCentredString(x + box_width/2, y + box_height - 34, etapa)
            c.setFont("Helvetica", 10)
            c.drawCentredString(x + box_width/2, y + box_height - 48, fecha)
            c.setFont("Helvetica", 10)
            c.drawCentredString(x + box_width/2, y + box_height - 60, responsable)
        finally:
            c.restoreState()
            c.showPage()
            c.save()

        overlay_stream.seek(0)
        overlay_pdf = PdfReader(overlay_stream)
        overlay_page = overlay_pdf.pages[0]

        for i, page in enumerate(reader.pages):
            page_to_add = page
            if i == 0:
                try:
                    page_to_add.merge_page(overlay_page)
                except Exception:
                    page_to_add.mergePage(overlay_page)
            writer.add_page(page_to_add)
        out = io.BytesIO()
        writer.write(out)
        out.seek(0)
        stamped_bytes = out.getvalue()
        return base64.b64encode(stamped_bytes)

