{
    'name': 'Document Trace',
    'version': '1.0.0',
    'summary': 'Gestión de trazabilidad de documentos comerciales',
    'description': 'Aplicación para rastrear documentos como facturas, órdenes y contratos en procesos internos.',
    'author': 'Leonardo',
    'website': 'https://tusitio.com',  # opcional, pero recomendado
    'category': 'Operations',
    'license': 'LGPL-3',  # recomendado en Odoo 18
    'depends': ['base', 'mail'],
    'data': [
        'security/ir.model.access.csv',
        'views/document_view.xml',
        'views/document_trace_form.xml',
        'views/trace_stage_views.xml',
        'views/document_trace_kanban.xml',
        'views/trace_stage_history_views.xml',
        


    ],
    'assets': {},  # podés agregar esto si luego usás JS/CSS personalizados
    'external_dependencies': {
        'python': [
            'pypdf',  # o PyPDF2
            'reportlab',
        ]
    },
    'installable': True,
    'application': True,
}