"""Synthetic fixed-environment comparison; no model, database or private files."""
import copy
import json
from statistics import median
from time import perf_counter
from .fixtures import generate
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial.repair import _repair_candidate
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer


def benchmark():
    times={key:[] for key in ('before','after','source_cold','cached_review')}
    for _ in range(7):
        fixture=generate(case='update');original=fixture.original._element;sources=from_fixture(fixture)
        plan=f.build_plan(fixture.data,[{'file':'original.docx','blocks':f.layout_document(original.body)},
            {'file':'notes.docx','financial':True,'blocks':f.layout_document(fixture.source._element.body)}])
        candidate=copy.deepcopy(original)
        started=perf_counter();_repair_candidate(candidate,plan,'Synthetic benchmark');times['before'].append(perf_counter()-started)
        current=copy.deepcopy(original)
        started=perf_counter();report=f.repair_document(current,plan,'Synthetic benchmark',sources);times['after'].append(perf_counter()-started)
        reviewer=OriginalReviewer(sources['materials'],sources['issuer_name']);times['source_cold'].append(reviewer.cold_seconds)
        started=perf_counter();passed,_,_=reviewer.check(original,candidate,{3});times['cached_review'].append(perf_counter()-started)
        assert passed and report['corrected']
    return {'iterations':7,'median_seconds':{key:round(median(values),6) for key,values in times.items()}}


if __name__=='__main__':print(json.dumps(benchmark()))
