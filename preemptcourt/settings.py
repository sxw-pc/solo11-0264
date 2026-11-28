CORE_MODULES=('guard','plan','loss')
MODULES=(*CORE_MODULES, 'package', 'loader', 'session')
DEMO=[(name,f'fixtures/{name}_normal.json') for name in CORE_MODULES]+[(name,f'fixtures/{name}_failure.json') for name in CORE_MODULES]+[('loss','fixtures/path.json')]
