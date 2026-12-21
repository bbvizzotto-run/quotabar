import datetime as dt
import unittest
from zoneinfo import ZoneInfo
from quota import codex_snapshot,value,reset_countdown
from claude_client import parse_usage,reset_epoch,UnsupportedUsage
class TestQuota(unittest.TestCase):
    def test_codex_windows(self):
        s=codex_snapshot({'primary':{'minutes':300,'remaining':73,'reset':360},'secondary':{'minutes':10080,'remaining':9,'reset':1800}},100)
        self.assertEqual(value(s,'5h',101),73)
        self.assertEqual(value(s,'7d',101),9)
        self.assertIsNone(value(s,'5h',461))
    def test_reset_countdown(self):
        s={'windows':{'5h':{'reset_at':100+4*3600+11*60},'7d':{'reset_at':100+3*86400+4*3600}}}
        self.assertEqual(reset_countdown(s,'5h',100),'4h11m')
        self.assertEqual(reset_countdown(s,'7d',100),'3d04h')
        self.assertEqual(reset_countdown(s,'5h',100+4*3600+11*60-30),'<1m')
        self.assertIsNone(reset_countdown(s,'5h',100+4*3600+11*60))
    def fixture(self):
        return {'local_command':'usage','duration_api_ms':0,'total_cost_usd':0,'num_turns':0,
                'usage':{'input_tokens':0,'output_tokens':0,'cache_creation_input_tokens':0,'cache_read_input_tokens':0},
                'is_error':False,'subtype':'success','result':'You are currently using your subscription to power your Claude Code usage\n\nCurrent session: 72% used · 2h 10m of 5h · resets Dec 20, 1:30am (America/Sao_Paulo)\nCurrent week (all models): 65% used · day 7 of 7 · resets Dec 20, 2am (America/Sao_Paulo)'}
    def now(self):
        return dt.datetime(2026,12,19,22,tzinfo=ZoneInfo('America/Sao_Paulo')).timestamp()
    def test_real_response_format(self):
        s=parse_usage(self.fixture(),self.now())
        self.assertEqual(value(s,'5h',self.now()),28)
        self.assertEqual(value(s,'7d',self.now()),35)
        self.assertEqual(s['windows']['5h']['reset_at']-self.now(),3.5*3600)
        self.assertEqual(s['windows']['7d']['reset_at']-self.now(),4*3600)
    def test_reject_inference(self):
        raw=self.fixture(); raw['num_turns']=1
        with self.assertRaises(UnsupportedUsage): parse_usage(raw,self.now())
    def test_reject_tokens(self):
        raw=self.fixture(); raw['usage']['input_tokens']=1
        with self.assertRaises(UnsupportedUsage): parse_usage(raw,self.now())
    def test_reject_not_local(self):
        raw=self.fixture(); raw.pop('local_command')
        with self.assertRaises(UnsupportedUsage): parse_usage(raw,self.now())
    def test_expired(self):
        with self.assertRaises(RuntimeError): parse_usage(self.fixture(),self.now()+5*3600)
    def test_year_rollover(self):
        now=dt.datetime(2026,12,31,23,tzinfo=ZoneInfo('America/Sao_Paulo')).timestamp()
        self.assertEqual(reset_epoch('resets Jan 1, 1am (America/Sao_Paulo)',now,5)-now,7200)
    def test_time_only_reset(self):
        # Same-day reset printed without a date.
        self.assertEqual(reset_epoch('resets 11:30pm (America/Sao_Paulo)',self.now(),5)-self.now(),5400)
    def test_relative_reset(self):
        self.assertEqual(reset_epoch('resets in 2h 10m',100,5),100+7800)
    def test_window_without_reset_still_shown(self):
        raw=self.fixture()
        raw['result']='Current session: 0% used\nCurrent week (all models): 40% used · resets Dec 20, 2am (America/Sao_Paulo)\nCurrent week (Sonnet only): 10% used'
        s=parse_usage(raw,self.now())
        self.assertEqual(value(s,'5h',self.now()),100)
        self.assertEqual(value(s,'7d',self.now()),60)
        self.assertEqual(s['extra'][0]['name'],'Current week (Sonnet only)')
    def test_current_cli_format(self):
        raw=self.fixture()
        raw['result']='You are currently using your subscription to power your Claude Code usage\n\nCurrent session: 1% used · 6m of 5h · resets Dec 19, 11pm (America/Sao_Paulo)\nCurrent week (all models): 2% used · day 2 of 7 · resets Dec 25, 2am (America/Sao_Paulo)'
        s=parse_usage(raw,self.now())
        self.assertEqual(value(s,'5h',self.now()),99)
        self.assertEqual(s['windows']['5h']['reset_at']-self.now(),3600)
    def test_no_fabricated_reset(self):
        self.assertIsNone(reset_epoch('resets Dec 18, 2am (America/Sao_Paulo)',self.now(),168))
if __name__=='__main__': unittest.main()
