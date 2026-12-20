import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';
import ts from 'typescript';
import * as data from '../app/lib/data.ts';

// Node's test runner does not resolve market-analysis.ts's extensionless "./data" import.
// Compile only that module and bind its import to the real data module, not a test stub.
const source = new URL('../app/lib/market-analysis.ts', import.meta.url);
const { outputText } = ts.transpileModule(readFileSync(source, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const exports = {};
runInNewContext(outputText, {
  exports,
  require(name) {
    if (name === './data') return data;
    throw new Error(`Unexpected eager import: ${name}`);
  },
}, { filename: source.href });
const { marketAnalysisForecasts } = exports;

test('published 7/4/1 payload displays persisted weekly and monthly means without 30 daily rows',()=>{
 const origin='2026-11-10';
 const periods=data.forecastTargetDate;
 const date=n=>new Date(Date.parse(origin+'T00:00:00Z')+n*86400000).toISOString().slice(0,10);
 const make=(h,s,e,step)=>({horizon:h,date:date(e),target_period_start:date(s),target_period_end:date(e),forecast_step:step,actual:null,predicted:100+step,name:'',covered_days:e-s+1,period_days:e-s+1});
 const weeks=Array.from({length:4},(_,i)=>make('weekly',i*7+1,i*7+7,i+1));
 const month=make('monthly',0,29,1);
 const p={forecastSource:'model',forecastOriginDate:origin,forecastData:[...Array.from({length:7},(_,i)=>make('daily',i+1,i+1,i+1)),...weeks,month]};
 assert.equal(marketAnalysisForecasts(p,'weekly').length,4);
 assert.equal(marketAnalysisForecasts(p,'monthly')[0]?.predicted,101);
});
