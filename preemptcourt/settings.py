MODULES=('guard','plan','loss')
DEMO=[(name,f'fixtures/{name}_normal.json') for name in MODULES]+[(name,f'fixtures/{name}_failure.json') for name in MODULES]+[('loss','fixtures/path.json')]
