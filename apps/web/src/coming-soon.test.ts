import assert from 'node:assert/strict';
import test from 'node:test';
import {comingSoonFeature} from './coming-soon.js';
test('all placeholder feature routes are recognized without swallowing update, integrity, QA or artifact results',()=>{
  for(const path of ['#review','#review?project=p','#/review','#/projects/p/review?tab=results'])assert.equal(comingSoonFeature(path),'复核募集书');
  for(const path of ['#generate','#generate?project=p&step=workpapers','#/generation'])assert.equal(comingSoonFeature(path),'文件生成');
  assert.equal(comingSoonFeature('#consistency?project=p'),'文件一致性检查');
  for(const path of ['#update','#integrity','#qa','#/projects/p/files','#/artifacts/a','#review-other'])assert.equal(comingSoonFeature(path),null);
});
