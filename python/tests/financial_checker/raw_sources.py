"""Serialize synthetic originals independently of any generated plan."""
from io import BytesIO


def originals(issuer,*documents):
    materials=[]
    for i,doc in enumerate(documents):
        stream=BytesIO();doc.save(stream)
        materials.append({'name':f'synthetic-{i}.xlsx' if hasattr(doc,'worksheets') else f'synthetic-{i}.docx',
                          'content':stream.getvalue()})
    return {'issuer_name':issuer,'materials':materials}


def from_fixture(fixture):
    return originals(fixture.data['target']['issuer_name'],fixture.source)
