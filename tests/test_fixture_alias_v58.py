import unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from final_selection_v40 import fixture_key
from publication_policy_v53 import fixture_identity,first_records
from result_sources_v51 import selection_key
class Aliases(unittest.TestCase):
 def test_alias_dedup_keeps_first_losing_tip_and_original_keys(self):
  a=dict(home='Venezia',away='Sassuolo',kickoff='2026-12-07T17:30:00Z',market='O15',firstPublishedAt='2026-12-07T08:00:00Z',id='first',result={'status':'lost'})
  b=dict(a,home='Venezia FC',market='B',firstPublishedAt='2026-12-07T09:00:00Z',id='later',result={'status':'won'})
  self.assertNotEqual(selection_key(a),selection_key(b))
  self.assertEqual(fixture_identity(a),fixture_identity(b))
  self.assertEqual(fixture_key(a),fixture_key(b))
  self.assertEqual([x['id'] for x in first_records([b,a])],['first'])
  for name in ['Venezia U19','Venezia Women','Venezia II']:
   self.assertNotEqual(fixture_identity(a),fixture_identity(dict(a,home=name)))
