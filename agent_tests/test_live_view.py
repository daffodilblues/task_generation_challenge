"""Run the viewer's actual call pairing logic against interleaved trace events."""

import shutil
import subprocess
import unittest
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "tracing" / "live_view.html"


@unittest.skipUnless(shutil.which("node"), "Node is required for viewer tests")
class LiveViewTest(unittest.TestCase):
    def run_js(self, test):
        page = PAGE.read_text()
        logic = page[page.index("function calls(") : page.index("const $ =")]
        script = "const assert = require('node:assert/strict');\n" + logic + test
        subprocess.run(["node"], input=script, text=True, check=True)

    def test_parallel_reports_are_separate_from_feedback_and_consumed_once(self):
        self.run_js("""
        const failed = {name:'witness_replays',passed:false,detail:'Unknown channel'};
        const report = {valid:false,checks:[{name:'title',passed:true},failed]};
        const submit = (number, issue_key, passed) => ({
          number,event:'tool_call',tool:'submit_task',input:{issue_key},outcome:{passed}
        });
        const [b,a,local] = calls([
          {event:'task_validation',issue_key:'A',report},
          {event:'task_validation',issue_key:'B',report:{valid:true}},
          submit(3,'B',true),submit(4,'A',false),submit(5,'A',false)
        ]);
        assert.deepEqual(outputViews(b).get('Validator JSON'),{valid:true});
        assert.deepEqual(outputViews(a).get('Failed checks (1)'),[failed]);
        assert.deepEqual(outputViews(a).get('Tool feedback'),{passed:false});
        assert.deepEqual(outputViews(a).get('Validator JSON'),report);
        assert.deepEqual([...outputViews(local).keys()],['Output']);
        """)

    def test_validation_failures_pair_only_with_their_own_retries(self):
        self.run_js("""
        const submit = (number, issue_key, passed) => ({
          number, event:'tool_call', tool:'submit_task', input:{issue_key}, outcome:{passed}
        });
        const rows = calls([
          submit(1,'A',false), submit(2,'B',true), submit(3,'A',false),
          submit(4,'A',true), submit(5,'A',true),
          {number:6,event:'suite_validation',report:{valid:false}},
          {number:7,event:'suite_validation',report:{valid:true}}
        ]);
        assert.deepEqual(rows.filter(r=>r.result).map(r=>[r.id,r.result]), [
          [1,'Failed'],[3,'Failed'],[4,'Retry passed'],[6,'Failed'],[7,'Retry passed']
        ]);
        """)

    def test_live_usage_counts_pending_requests_and_free_cache_hits(self):
        self.run_js("""
        const log = [
          {event:'run_started',time:'2026-01-01T00:00:00Z',model_limit:12,workspace_limit:90},
          {event:'model_request'}, {event:'model_retry'}, {event:'model_reply'}, {event:'model_request'},
          {event:'workspace_read',cost:1}, {event:'workspace_read',cost:0,cached:true}
        ];
        const stats = runStats(log, true, Date.parse('2026-01-01T01:02:03Z'));
        assert.equal(stats.elapsed, '01:02:03');
        assert.equal(stats.model, '3/12');
        assert.equal(stats.workspace, '1/90');
        """)

    def test_old_runs_stop_at_the_final_event_without_guessing_limits(self):
        self.run_js("""
        const log = [
          {event:'run_started',time:'2026-01-01T23:59:59Z'},
          {event:'model_request'}, {event:'workspace_read',cached:true},
          {event:'run_failed',time:'2026-01-02T00:00:05Z'}
        ];
        const stats = runStats(log, false);
        assert.equal(stats.elapsed, '00:00:06');
        assert.equal(stats.model, '1');
        assert.equal(stats.workspace, '0');
        """)

    def test_parallel_replies_and_pending_requests(self):
        self.run_js("""
        const log = ['A','B'].flatMap(agent => [
          {event:'instructions', agent, system:agent, tools:[]},
          {event:'model_request',agent, new_message:{role:'user',content:agent}}
        ]);
        log.push({event:'model_reply',agent:'B',output:[{text:'second'}]});
        assert.equal(calls(log)[0].output, undefined);
        log.push({event:'model_reply',agent:'A',output:[{text:'first'}]});
        const [a,b] = calls(log);
        assert.equal(a.output[0].text, 'first');
        assert.equal(b.output[0].text, 'second');
        assert.equal(b.input.input[0].content, 'B');
        """)

    def test_retries_preserve_prior_inputs_and_tool_results(self):
        self.run_js("""
        const outcome = {passed:false,problems:['missing owner']};
        const call = {type:'function_call',call_id:'abc',arguments:'{"key":"A"}'};
        const rows = calls([
          {event:'instructions', agent:'A',system:'rules',tools:[]},
          {event:'model_request',agent:'A',new_message:{role:'user',content:'start'}},
          {event:'model_reply',agent:'A',output:[call]},
          {event:'tool_call',agent:'A',tool:'submit_task',input:{issue_key:'A'},outcome},
          {event:'model_request',agent:'A',new_message:{type:'function_call_output'}},
          {event:'suite_validation',input:{tasks:[1]},report:{valid:true}}
        ]);
        assert.equal(rows[0].input.input.length, 2);
        assert.deepEqual(rows[1].output, outcome);
        assert.equal(rows[2].input.input.length, 4);
        assert.deepEqual(rows[2].input.input[3],{type:'function_call_output',call_id:'abc',output:outcome});
        assert.equal(JSON.parse(pretty(rows[0].output))[0].arguments.key,'A');
        assert.deepEqual(rows[3].input.tasks,[1]);
        assert.equal(rows[3].output.valid,true);
        """)
