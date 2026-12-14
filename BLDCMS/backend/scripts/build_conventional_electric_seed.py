"""Generate an additive, guarded Conventional Electric Testing seed from reviewed JSON."""
import json
from pathlib import Path
import re
import sys

def q(x):
 return 'NULL' if x is None else "'"+str(x).replace("'","''")+"'"
def validate(s):
 assert s['template_code']=='CONV-ELEC-TBTA' and s['technology']=='CONVENTIONAL'
 assert s['template_name']=='Electric Testing'
 seen={}; parents=set()
 for i,f in enumerate(s['fields'],1):
  k=f['field_key']; assert re.fullmatch('[a-zA-Z0-9_]{1,80}',k) and k not in seen
  assert f['display_order']==i and 1<=f['source_page']<=10
  assert len(f['label_en'])<=1000 and f['default_value'] is None
  assert f['field_type'] in ['text','group']
  if f['parent_key']:
   assert seen[f['parent_key']]['field_type']=='group'; parents.add(f['parent_key'])
  seen[k]=f
 assert all(f['field_key'] in parents for f in s['fields'] if f['field_type']=='group')
 assert {f['source_page'] for f in s['fields']}==set(range(1,11))

def build(s):
 validate(s)
 lines=['-- Generated from scripts/data/tbta_electric_conventional_v1.json.', '-- Additive only; inert until migration 084. No historical records are updated.', 'BEGIN;', "SET LOCAL lock_timeout='5s';", 'DO $$ DECLARE t integer; sec integer; f integer; n integer; BEGIN', "SELECT id INTO STRICT sec FROM sections WHERE name='SHIFT';", "IF EXISTS (SELECT 1 FROM checksheet_templates WHERE template_code='CONV-ELEC-TBTA') THEN RAISE EXCEPTION 'CONV-ELEC-TBTA already exists'; END IF;", "IF EXISTS (SELECT 1 FROM checksheet_templates WHERE technology='CONVENTIONAL' AND lower(template_name)='electric testing') THEN RAISE EXCEPTION 'Conventional Electric Testing already exists'; END IF;", "INSERT INTO checksheet_templates(template_code,version,section_id,technology,template_name,description,is_active) VALUES ('CONV-ELEC-TBTA',1,sec,'CONVENTIONAL','Electric Testing','Conventional Test Before / Test After. Complete 10-page TA & TB Conventional-1.pdf: pneumatic, electrical, MV drop, voltage and TM current. English values used by user direction.',TRUE) RETURNING id INTO t;"]
 for row in s['fields']:
  parent='NULL' if not row['parent_key'] else "current_setting('bldcms.ce_"+row['parent_key']+"')::int"
  models='NULL' if not row['loco_models'] else 'ARRAY['+','.join(q(x) for x in row['loco_models'])+']::text[]'
  values=['t',q(row['field_key']),q(row['label_en']),q(row['field_type']),str(row['display_order']),str(row['required']).upper(),'TRUE','FALSE',str(row['source_page']),parent,q(row['unit']),q(row['standard_value']),q(row['help_text']),models]
  lines += ['INSERT INTO template_fields(template_id,field_key,field_label,field_type,display_order,required,is_active,is_deleted,page_number,parent_field_id,unit,standard_value,help_text,loco_models) VALUES ('+','.join(values)+') RETURNING id INTO f;', "PERFORM set_config('bldcms.ce_"+row['field_key']+"',f::text,true);"]
 lines += [f"SELECT count(*) INTO n FROM template_fields WHERE template_id=t; IF n <> {len(s['fields'])} THEN RAISE EXCEPTION 'Field count mismatch'; END IF;", "IF EXISTS(SELECT 1 FROM checksheet_template_applicability WHERE template_id=t) THEN RAISE EXCEPTION 'Seed must remain inert'; END IF;",'END $$;', 'COMMIT;']
 return '\n'.join(lines)+'\n'
if __name__=='__main__':
 source=Path(sys.argv[1]); destination=Path(sys.argv[2]); destination.write_text(build(json.loads(source.read_text())))
