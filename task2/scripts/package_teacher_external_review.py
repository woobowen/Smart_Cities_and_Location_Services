"""Create and verify a fixed-Git GPT review package after remote publication.
Git-backed bytes come from git show at the specified commit, not working files.
Generated render/audit material is labeled separately and hash-verified.
"""
from pathlib import Path,PurePosixPath
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
import argparse,hashlib,json,subprocess,zipfile,stat
ROOT=Path(__file__).resolve().parents[2]
def git(*args):return subprocess.check_output(['git',*args],cwd=ROOT)
def digest(data):return hashlib.sha256(data).hexdigest()
def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--commit',required=True);args=parser.parse_args();sha=args.commit
 assert git('rev-parse','HEAD').decode().strip()==sha
 remote=git('ls-remote','origin','refs/heads/main').decode().split()[0];assert remote==sha
 short=sha[:12];out=ROOT/f'releases/teacher-submission/Experiment2_Teacher_Final_GPT_Review_{short}.zip'
 assert not out.exists()
 changed=git('diff-tree','--no-commit-id','--name-only','-r','-z',sha).decode().split('\0');changed=[p for p in changed if p and not p.endswith('.pptx')]
 extra=['AGENTS.md','docs/research/SMART_CITIES_RESEARCH_PROTOCOL.md','docs/report-writing/SMART_CITIES_REPORT_WRITING_GUIDE.md','docs/design-system/SMART_CITIES_VISUAL_SYSTEM.md','docs/process-report/WORKFLOW_INTERACTION_EVIDENCE_PROTOCOL.md','tools/skills/publication-plots/SKILL.md','templates/latex/common/p2_cloud_sorbet_colors.tex']
 payload={};objects=[]
 for path in sorted(set(changed+extra)):
  data=git('show',sha+':'+path);name='repository/'+path;payload[name]=data
  objects.append({'archive_path':name,'repository_path':path,'git_blob':git('rev-parse',sha+':'+path).decode().strip(),'sha256':digest(data),'bytes':len(data)})
 teacher='releases/teacher-submission/Experiment2_Teacher_Submission_FINAL_20261113.zip';teacherbytes=git('show',sha+':'+teacher)
 with zipfile.ZipFile(__import__('io').BytesIO(teacherbytes)) as z:
  assert z.testzip() is None
  members=[{'name':n,'bytes':len(z.read(n)),'sha256':digest(z.read(n))} for n in z.namelist()]
 payload['TEACHER_ZIP_MEMBERS.json']=json.dumps({'zip_path':teacher,'zip_sha256':digest(teacherbytes),'members':members},ensure_ascii=False,indent=2).encode()
 # Rendering supplements are labeled generated, never falsely mapped to Git blobs.
 renders=[];renderpaths=sorted((ROOT/'task2/evidence/teacher_submission_20261113/build/pages').glob('*.png'))
 renderpaths += [ROOT/'task2/reports/teacher_submission_20261113/figures'/n for n in ['income_candidate_A.png','income_candidate_B.png']]
 renderpaths += [ROOT/'task2/evidence/teacher_submission_20261113/build/ppt/page25.png']
 for p in renderpaths:
  name='generated/'+p.name
  if p.name.startswith('income_'):name='generated/candidates/'+p.name
  if p.name=='page25.png':name='generated/teacher_PPT2_page25.png'
  data=p.read_bytes();payload[name]=data;renders.append({'archive_path':name,'sha256':digest(data),'bytes':len(data),'role':'actual raster rendering of source; not raw Human–AI evidence'})
 payload['GIT_OBJECTS.json']=json.dumps({'commit':sha,'objects':objects},ensure_ascii=False,indent=2).encode()
 payload['GENERATED_RENDERINGS.json']=json.dumps(renders,indent=2).encode()
 fixed={'repository':'https://github.com/woobowen/Smart_Cities_and_Location_Services','branch':'main','commit':sha,'remote_main_sha':remote,'teacher_zip_sha256':digest(teacherbytes),'created_utc':datetime.now(timezone.utc).isoformat(),'states':{'engineering':'READY_FOR_GPT_EXTERNAL_REVIEW','teacher_package':'TEACHER_SUBMISSION_PACKAGE_READY','external_review':'NOT_YET_PERFORMED','understanding':'NOT_ASSESSED','submission':'NOT_SENT'}}
 receipt=ROOT/f'releases/teacher-submission/REMOTE_VERIFICATION_{short}.json'
 if receipt.exists():payload['REMOTE_VERIFICATION.json']=receipt.read_bytes()
 payload['FIXED_COMMIT.json']=json.dumps(fixed,ensure_ascii=False,indent=2).encode()
 index=f'''# GPT外部二次审核包\n\n固定审查对象：{fixed['repository']}/tree/{sha}\n\nBranch main，完整commit与已读remote SHA：`{sha}`。\n\n先读repository/task2/review/teacher_submission_20261113/REVIEW_INDEX.md，再逐项核对新矩阵、时间定义/事件账本审计、纯送客距离对照、图型候选、10页PDF/200dpi页面、Notebook九题与fresh执行、教师ZIP的117成员与SHA。实际教师ZIP在repository/{teacher}，可再次独立解包核验两PDF/两Notebook。Process保持获准字节，其source路径和SHA见矩阵。\n\n所有repository/成员均从git show固定commit取得，GIT_OBJECTS记录blob及SHA；generated/仅为最终PDF/PPT或候选图真实渲染，另列哈希。FILE_SHA256覆盖除自身外的全部文件。PPT二进制位于固定远程根目录，包内提供全文XML提取、身份哈希及第25页实际渲染，避免重复分发约19MB课件。\n\n内部检查真实，但原生子Agent无执行工具：另写数值参考程序由主线程执行，不伪造子Agent运行；文本独立审查和作者逐页目视分别记身份。未重新训练所有模型、未重跑原115EA。无原始签到、逐条代理、私有trace/genes或录屏，需合法获取数据才能重算完整事件；公开作者下载和独立解包重放均有实际回执。\n\n请分别报告源码/数值/图表/正文/Notebook/ZIP核验的对象、方法和未覆盖部分。当前没有GPT外部二审PASS或用户最终确认；Understanding未验收，邮件未发送。\n'''
 payload['REVIEW_INDEX.md']=index.encode()
 payload['FILE_SHA256.txt']=''.join(f'{digest(data)}  {name}\n' for name,data in sorted(payload.items())).encode()
 prefix=f'Experiment2_Teacher_Final_GPT_Review_{short}/';now=datetime.now(ZoneInfo('America/New_York'));dt=(now.year,now.month,now.day,now.hour,now.minute,now.second)
 with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
  for name,data in sorted(payload.items()):
   item=zipfile.ZipInfo(prefix+name,date_time=dt);item.compress_type=zipfile.ZIP_DEFLATED;item.external_attr=0o100644<<16;z.writestr(item,data)
 with zipfile.ZipFile(out) as z:
  assert z.testzip() is None
  for info in z.infolist():
   path=PurePosixPath(info.filename);assert not path.is_absolute() and '..' not in path.parts and not stat.S_ISLNK(info.external_attr>>16)
  assert len(z.namelist())==len(set(z.namelist()))==len(payload)
  manifest=z.read(prefix+'FILE_SHA256.txt').decode().splitlines()
  for line in manifest:
   h,name=line.split('  ',1);assert digest(z.read(prefix+name))==h
  for item in objects:
   assert z.read(prefix+item['archive_path'])==git('show',sha+':'+item['repository_path'])
 result={'status':'PASS_CRC_MEMBER_SHA_AND_FIXED_GIT_OBJECT_EQUIVALENCE','zip':str(out),'bytes':out.stat().st_size,'sha256':digest(out.read_bytes()),'members':len(payload),'git_backed_members':len(objects),'commit':sha,'remote_sha':remote,'teacher_zip_sha256':digest(teacherbytes)}
 (out.parent/f'GPT_REVIEW_PACKAGE_RECEIPT_{short}.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
