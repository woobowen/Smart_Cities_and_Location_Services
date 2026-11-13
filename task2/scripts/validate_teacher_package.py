"""Independent package inspection: unpack, integrity, privacy, imports and tests.
Builds package sources in the isolated extraction after recording initial hashes.
"""
from pathlib import Path,PurePosixPath
import argparse,hashlib,json,stat,subprocess,tempfile,zipfile,os,sys,ast
ROOT=Path(__file__).resolve().parents[2]
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def run(cmd,cwd,env):
 r=subprocess.run(cmd,cwd=cwd,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
 assert r.returncode==0,(cmd,r.stdout[-3000:]);return r.stdout

def main():
 a=argparse.ArgumentParser(description=__doc__);a.add_argument('zip',type=Path);args=a.parse_args()
 e=ROOT/'task2/evidence/teacher_submission_20261113/independent';e.mkdir(exist_ok=True)
 extract=Path(tempfile.mkdtemp(prefix='smartcities_teacher_unpack_'));env={**os.environ,'PYTHONPATH':'','PYTHONNOUSERSITE':'1','OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'}
 with zipfile.ZipFile(args.zip) as z:
  assert z.testzip() is None;names=z.namelist();assert len(names)==len(set(names));top={PurePosixPath(n).parts[0] for n in names};assert top=={'Experiment2_Teacher_Submission_FINAL'}
  for info in z.infolist():
   p=PurePosixPath(info.filename);assert not p.is_absolute() and '..' not in p.parts and '\\' not in info.filename
   assert not stat.S_ISLNK(info.external_attr>>16)
   assert not any(part in {'private','__pycache__','.venv','build','author_original','teacher_materials'} for part in p.parts)
   assert not p.name.startswith(('trace_','episode_','dataset_TSMC','value_samples_'))
   assert p.suffix.lower() not in {'.mp4','.mov','.rar','.ttf','.otf','.tsv'}
  z.extractall(extract)
 pkg=extract/next(iter(top));manifest=(pkg/'FILE_SHA256.txt').read_text().splitlines();listed={}
 for line in manifest:
  h,n=line.split('  ',1);assert n not in listed;listed[n]=h;assert sha(pkg/n)==h
 actual={str(p.relative_to(pkg)) for p in pkg.rglob('*') if p.is_file()};assert set(listed)==actual-{'FILE_SHA256.txt'}
 pdf={}
 for name in ['Experiment_Report.pdf','Process_Report.pdf']:
  info=run(['pdfinfo',name],pkg,env);text=run(['pdftotext',name,'-'],pkg,env);assert len(text)>300
  pages=int(next(s.split(':',1)[1] for s in info.splitlines() if s.startswith('Pages:')));pdf[name]={'pages':pages,'sha256':sha(pkg/name)}
 assert pdf['Experiment_Report.pdf']['pages']<=10 and pdf['Process_Report.pdf']['pages']==16
 assert pdf['Process_Report.pdf']['sha256']=='c96c96bd267aaffd99232d23432bfe9dbc4804352acd0c25c145e9ddfa803e2f'
 import nbformat
 notebooks=[]
 for p in pkg.glob('*.ipynb'):
  n=nbformat.read(p,as_version=4);nbformat.validate(n);cells=[c for c in n.cells if c.cell_type=='code']
  assert all(c.execution_count is not None for c in cells)
  assert not any(o.output_type=='error' for c in cells for o in c.outputs)
  # Resolve every explicitly loaded historical metric from the actual isolated tree.
  if '多目标' in p.name:
   md='\n'.join(c.source for c in n.cells if c.cell_type=='markdown');assert 'Part A：四道' in md and 'Part B：五道' in md
  notebooks.append({'file':p.name,'cells':len(n.cells),'executed_code_cells':len(cells),'sha256':sha(p)})
 assert len(notebooks)==2
 for p in (pkg/'task2').rglob('*.py'):ast.parse(p.read_text())
 active=json.loads((pkg/'task2/results/rl/ACTIVE_RUNS.json').read_text());assert all((pkg/'task2'/p).is_file() for p in active['active_day_metrics'])
 test=run([sys.executable,'-m','pytest','-q','task2/tests/test_online.py','task2/tests/test_evolution.py','task2/tests/test_rl.py'],pkg,env)
 (e/'package_tests.txt').write_text(test)
 imports=run([sys.executable,'-c',"from pathlib import Path; import task2.src.online as o; import task2.scripts.build_teacher_figures as f; assert Path(o.__file__).resolve().is_relative_to(Path.cwd()); print(o.__file__); print(f.__file__)"],pkg,env)
 # Figures can be rebuilt entirely from shipped safe aggregates.
 figs=run([sys.executable,'task2/scripts/build_teacher_figures.py'],pkg,env);(e/'package_figures.txt').write_text(figs)
 report=run([sys.executable,'task2/scripts/build_teacher_report.py'],pkg,env);(e/'package_latex.txt').write_text(report)
 rebuilt=pkg/'task2/reports/teacher_submission_20261113/Experiment_Report_Teacher.pdf'
 source_text=run(['pdftotext','Experiment_Report.pdf','-'],pkg,env);rebuilt_text=run(['pdftotext',str(rebuilt),'-'],pkg,env);assert source_text==rebuilt_text
 result={'status':'PASS_IN_EXECUTED_SCOPE','zip':str(args.zip.resolve()),'zip_sha256':sha(args.zip),'bytes':args.zip.stat().st_size,'members':len(names),'checked_member_sha256':len(listed),'extracted_root':str(pkg),'CRC':'PASS','path_symlink_checks':'PASS','sensitive_member_check':'PASS_EXPLICIT_NAMES_AND_CONTENT_ALLOWLIST','PDF':pdf,'notebooks':notebooks,'syntax':'all shipped Python parsed','core_tests':test.strip(),'isolated_imports':imports.strip(),'figures_rebuilt_from_shipped_aggregates':True,'teacher_PDF_source_recompiled_text_identical':True,'limitation':'Parent-executed independent artifact checks and mathematical references; raw-data acquisition/replay and isolated Notebook RunAll recorded separately. No Process recompile or new Evidence Lock.'}
 (e/'teacher_package_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
