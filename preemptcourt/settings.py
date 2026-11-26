MODULES=('guard','plan','loss','notice','archive')
DEMO=[(name,f'fixtures/{name}_normal.json') for name in MODULES[:3]]+[(name,f'fixtures/{name}_failure.json') for name in MODULES[:3]]+[('loss','fixtures/path.json')]
