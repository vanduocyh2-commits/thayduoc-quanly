from schema_startup import secure_postgres_tables
from assignment_reminders import normalize_reminder,process_reminders
"""Independent school portal for Render. No ChatGPT or Cloudflare dependency."""
import os,json,re,hmac,secrets,hashlib,time,io,unicodedata,zipfile,math,base64,urllib.parse,logging
from collections import Counter
from pathlib import Path
from datetime import datetime,timezone
from functools import wraps
from flask import Flask,request,jsonify,g,send_from_directory,send_file,make_response
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash,check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
from sqlalchemy import create_engine,MetaData,Table,Column,String,Integer,Text,LargeBinary,ForeignKey,UniqueConstraint,select,insert,update,delete,and_,func
from sqlalchemy.exc import IntegrityError
from sqlalchemy import text as sql_text
from answer_keys import read_answer_keys
from pdf_conversion import convert_docx_to_pdf,convert_office_to_pdf,ConversionError
from exam_updates import class_grade,matches_grade,check_update,regrade_submission
from exam_results import with_best_result,grade_attempt,attach_attempt_times
from school_uploads import read_attachment
from student_credentials import seal_password,open_password,hash_fingerprint
from r2_storage import config_state as r2_config_state, put_object as r2_put_object, get_object_bytes as r2_get_object_bytes, delete_object as r2_delete_object
from google_drive_storage import exchange_code as drive_exchange_code, refresh_access_token as drive_refresh_access_token, upload_file as drive_upload_file, download_file as drive_download_file, delete_file as drive_delete_file, DriveError

metadata=MetaData()
members=Table('school_members',metadata,Column('id',String,primary_key=True),Column('username',String,unique=True,nullable=False),Column('password_hash',Text,nullable=False),Column('name',String,nullable=False),Column('email',String),Column('role',String,nullable=False),Column('disabled',Integer,nullable=False,default=0))
courses=Table('school_courses',metadata,Column('id',String,primary_key=True),Column('name',String,nullable=False),Column('subject',String,nullable=False),Column('teacher_id',String,ForeignKey('school_members.id'),nullable=False))
enrollments=Table('school_enrollments',metadata,Column('course_id',String,ForeignKey('school_courses.id'),primary_key=True),Column('member_id',String,ForeignKey('school_members.id'),primary_key=True))
records=Table('school_records',metadata,Column('id',String,primary_key=True),Column('course_id',String,ForeignKey('school_courses.id'),nullable=False),Column('kind',String,nullable=False),Column('author_id',String,ForeignKey('school_members.id'),nullable=False),Column('data',Text,nullable=False),Column('created_at',String,nullable=False))
submissions=Table('school_submissions',metadata,Column('id',String,primary_key=True),Column('assignment_id',String,ForeignKey('school_records.id'),nullable=False),Column('member_id',String,ForeignKey('school_members.id'),nullable=False),Column('data',Text,nullable=False),Column('created_at',String,nullable=False),UniqueConstraint('assignment_id','member_id'))
attempt_exams=Table('school_attempt_exams',metadata,Column('assignment_id',String,ForeignKey('school_records.id',ondelete='CASCADE'),primary_key=True),Column('member_id',String,ForeignKey('school_members.id',ondelete='CASCADE'),primary_key=True),Column('attempt',Integer,primary_key=True),Column('data',Text,nullable=False))
exam_clocks=Table('school_exam_clocks',metadata,Column('assignment_id',String,ForeignKey('school_records.id',ondelete='CASCADE'),primary_key=True),Column('member_id',String,ForeignKey('school_members.id',ondelete='CASCADE'),primary_key=True),Column('attempt',Integer,primary_key=True),Column('started_at',Integer,nullable=False))
teacher_registrations=Table('school_teacher_registrations',metadata,Column('id',String,primary_key=True),Column('username',String,unique=True,nullable=False),Column('name',String,nullable=False),Column('email',String),Column('password_hash',String,nullable=False),Column('status',String,nullable=False),Column('created_at',String,nullable=False),Column('reviewed_at',String),Column('reviewed_by',String),Column('member_id',String))
sessions=Table('school_sessions',metadata,Column('token_hash',String,primary_key=True),Column('member_id',String,ForeignKey('school_members.id'),nullable=False),Column('csrf',String,nullable=False),Column('expires_at',Integer,nullable=False))
limits=Table('school_login_limits',metadata,Column('key',String,primary_key=True),Column('failures',Integer,nullable=False),Column('expires_at',Integer,nullable=False))

library_files=Table('school_library_files',metadata,Column('id',String,primary_key=True),Column('record_id',String,ForeignKey('school_records.id'),unique=True,nullable=False),Column('name',String,nullable=False),Column('mime',String,nullable=False),Column('size',Integer,nullable=False),Column('content',LargeBinary,nullable=False))

exam_files=Table('school_exam_variant_files',metadata,Column('id',String,primary_key=True),Column('record_id',String,ForeignKey('school_records.id'),nullable=False),Column('code',String,nullable=False),Column('name',String,nullable=False),Column('mime',String,nullable=False),Column('size',Integer,nullable=False),Column('content',LargeBinary,nullable=False),UniqueConstraint('record_id','code'))

# R2 object metadata only; PDF bytes remain in the private Cloudflare bucket.
exam_object_files=Table('school_exam_object_files',metadata,Column('id',String,primary_key=True),Column('record_id',String,ForeignKey('school_records.id'),nullable=False),Column('slot',String,nullable=False),Column('storage_key',String,nullable=False),Column('name',String,nullable=False),Column('mime',String,nullable=False),Column('size',Integer,nullable=False),UniqueConstraint('record_id','slot'))
integrations=Table('school_integrations',metadata,Column('id',String,primary_key=True),Column('value',Text,nullable=False),Column('updated_at',String,nullable=False))

rosters=Table('school_rosters',metadata,Column('id',String,primary_key=True),Column('course_id',String,ForeignKey('school_courses.id'),nullable=False),Column('author_id',String,ForeignKey('school_members.id'),nullable=False),Column('data',Text,nullable=False),Column('status',String,nullable=False),Column('created_at',String,nullable=False))
class_requests=Table('school_class_requests',metadata,Column('id',String,primary_key=True),Column('author_id',String,ForeignKey('school_members.id'),nullable=False),Column('data',Text,nullable=False),Column('status',String,nullable=False),Column('created_at',String,nullable=False),Column('reviewed_at',String),Column('reviewed_by',String),Column('course_id',String,ForeignKey('school_courses.id')))
submission_files=Table('school_submission_files',metadata,Column('id',String,primary_key=True),Column('submission_id',String,ForeignKey('school_submissions.id'),nullable=False),Column('attempt_count',Integer,nullable=False),Column('name',String,nullable=False),Column('mime',String,nullable=False),Column('size',Integer,nullable=False),Column('content',LargeBinary,nullable=False))
exam_resources=Table('school_exam_resources',metadata,Column('id',String,primary_key=True),Column('record_id',String,ForeignKey('school_records.id'),nullable=False),Column('kind',String,nullable=False),Column('name',String,nullable=False),Column('mime',String,nullable=False),Column('size',Integer,nullable=False),Column('content',LargeBinary,nullable=False),UniqueConstraint('record_id','kind'))

student_credentials=Table('school_student_credentials',metadata,Column('member_id',String,ForeignKey('school_members.id'),primary_key=True),Column('encrypted_password',Text,nullable=False),Column('hash_fingerprint',String,nullable=False),Column('updated_at',String,nullable=False),Column('updated_by',String,ForeignKey('school_members.id'),nullable=False))
account_audits=Table('school_account_audits',metadata,Column('id',String,primary_key=True),Column('actor_id',String,ForeignKey('school_members.id'),nullable=False),Column('student_id',String,ForeignKey('school_members.id'),nullable=False),Column('action',String,nullable=False),Column('details',Text,nullable=False),Column('created_at',String,nullable=False))

class AppError(Exception):
 def __init__(self,message,status=400):self.message=message;self.status=status

def fail(message,status=400):raise AppError(message,status)
def text(v,maxlen=200,required=True):
 if not isinstance(v,str) or len(v)>maxlen or (required and not v.strip()):fail('Nội dung chưa hợp lệ.')
 return v.strip()
def normalized_short(value,ignore_case=False):
 value=' '.join(value.strip().split())
 if re.fullmatch(r'[+-]?(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?',value):value=value.replace(',', '.')
 return value.casefold() if ignore_case else value
def validate_auto_question(q):
 if not isinstance(q,dict):fail('Câu hỏi chưa hợp lệ.')
 text(q.get('text'),2000)
 kind=q.get('type','quiz')
 if kind not in ['quiz','truefalse','short']:fail('Dạng câu hỏi chưa hợp lệ.')
 if kind in ['quiz','truefalse']:
  if not isinstance(q.get('answers'),list) or len(q['answers'])!=4:fail('Cần đủ 4 phương án / ý.')
  for answer in q['answers']:text(answer,1000)
 if kind=='quiz' and (type(q.get('correct')) is not int or not 0<=q['correct']<=3):fail('Chọn đáp án A–D.')
 if kind=='truefalse' and (not isinstance(q.get('correct'),list) or len(q['correct'])!=4 or any(type(v) is not bool for v in q['correct'])):fail('Cần đáp án Đúng / Sai cho đủ 4 ý.')
 if kind=='short':
  text(q.get('correct'),200)
  if type(q.get('ignoreCase',False)) is not bool:fail('Cấu hình trả lời ngắn không hợp lệ.')
def auto_question_score(q,answer,mode,weighted):
 if answer is None:return 0
 kind=q.get('type','quiz');points=q.get('points',0) if weighted else 1
 if kind=='truefalse':
  if not isinstance(answer,list) or len(answer)!=4 or any(v is not None and type(v) is not bool for v in answer):fail('Cần trả lời đủ 4 ý Đúng / Sai.')
  right=sum(type(a) is bool and a==b for a,b in zip(answer,q['correct']))
  return points*(right/4 if mode=='equal' else [0,.1,.25,.5,1][right])
 if kind=='short':
  if not isinstance(answer,str) or not answer.strip():return 0
  value=text(answer,200)
  return points if normalized_short(value,q.get('ignoreCase',False))==normalized_short(q['correct'],q.get('ignoreCase',False)) else 0
 if type(answer) is not int or not 0<=answer<=3:fail('Cần chọn đáp án A–D.')
 return points if answer==q['correct'] else 0

def assigned_exam(data,rid,mid):
 variants=data.get('variants',[])
 if not variants:return data
 index=int(hashlib.sha256((rid+':'+mid).encode()).hexdigest(),16)%len(variants)
 v=next((v for v in variants if data.get('codePolicy')=='fixed' and v['code']==data.get('fixedExamCode')),variants[index])
 return {**data,'questions':v['questions'],'essays':v['essays'],'examCode':v['code'],'file':v.get('file',data.get('file'))}
def retake_exam(base,bank,seen):
 import copy
 result=copy.deepcopy(base)
 if not base.get('randomRetake') or not base.get('composed') or base.get('file'):return result
 used=set()
 def norm(v):return ' '.join(str(v or '').casefold().split())
 def choose(q):
  original=str(q.get('sourceBankId') or q.get('bankId') or q.get('id') or '')
  candidates=[]
  for row in bank:
   try:
    b=json.loads(row['data']);bid=str(row['id'])
    if not isinstance(b,dict):continue
   except (ValueError, TypeError, KeyError):
    continue
   if bid in used or bid in seen or bid==original:continue
   if any(norm(b.get(k))!=norm(q.get(k) or (base.get(k) if k in ('grade','subject','curriculum') else '')) for k in ('grade','subject','curriculum','chapter','lesson','type','level')):continue
   try:
    if abs(float(b.get('points') or 0)-float(q.get('points') or 0))>0.001:continue
   except (ValueError, TypeError, OverflowError):
    continue
   if not str(b.get('text') or '').strip():continue
   if b.get('type') in ('quiz','truefalse','short'):
    try:validate_auto_question(b)
    except AppError:continue
   candidates.append((bid,b))
  if not candidates:return copy.deepcopy(q)
  bid,b=secrets.choice(candidates);used.add(bid)
  return {**copy.deepcopy(b),'id':secrets.token_hex(12),'sourceBankId':bid}
 result['questions']=[choose(q) for q in base.get('questions',[])]
 result['essays']=[choose(q) for q in base.get('essays',[])]
 return result

def configure_code_policy(data,policy='random',fixed=''):
 codes=[v['code'] for v in data.get('variants',[])]
 if policy not in ['random','fixed'] or (policy=='fixed' and fixed not in codes):fail('Chọn cách phân và mã đề hợp lệ.')
 data.update(codePolicy=policy,fixedExamCode=fixed if policy=='fixed' else '')

def question_signature(q):
 kind=q.get('type','quiz')
 d={k:q.get(k) for k in ['text','points','topic','level','outcome']};d['type']=kind
 if kind=='quiz':d.update(answers=sorted(q['answers']),correct=q['answers'][q['correct']])
 elif kind=='truefalse':d.update(answers=q['answers'],correct=q['correct'])
 elif kind=='short':d.update(correct=q['correct'],ignoreCase=q.get('ignoreCase',False))
 return json.dumps(d,sort_keys=True,ensure_ascii=False)
def validate_variants(data):
 variants=data.get('variants',[])
 if not isinstance(variants,list) or len(variants)>10:fail('Tối đa 10 mã đề.')
 base=Counter(question_signature(q) for q in data['questions']+data.get('essays',[]));codes=set()
 for v in variants:
  if not isinstance(v,dict) or not isinstance(v.get('code'),str) or not re.fullmatch(r'\d{3,4}',v['code']) or v['code'] in codes:fail('Mã đề phải khác nhau, gồm 3–4 chữ số.')
  codes.add(v['code'])
  if not isinstance(v.get('questions'),list) or not isinstance(v.get('essays'),list) or len(v['questions'])!=len(data['questions']) or len(v['essays'])!=len(data.get('essays',[])):fail('Mã đề phải giữ đủ câu của đề gốc.')
  for q in v['questions']:validate_auto_question(q)
  for q in v['essays']:
   if not isinstance(q,dict) or q.get('type')!='essay':fail('Câu tự luận trong mã đề chưa hợp lệ.')
  if data.get('source')=='uploaded':
   validate_exam_data({**data,'questions':v['questions'],'essays':v['essays'],'variants':[]})
   continue
  try:valid=Counter(question_signature(q) for q in v['questions']+v['essays'])==base
  except (TypeError,KeyError,IndexError):valid=False
  if not valid:fail('Bản đảo phải giữ nguyên nội dung, thang điểm và đáp án đúng của đề gốc.')

def validate_exam_data(d):
 if d.get('type') not in ['essay','quiz','mixed']:fail('Hình thức chưa hợp lệ.')
 if type(d.get('randomRetake',False)) is not bool:fail('Tùy chọn thi lại ngẫu nhiên không hợp lệ.')
 if d.get('randomRetake') and not d.get('composed'):fail('Chỉ hỗ trợ thi lại ngẫu nhiên với đề soạn trực tiếp.')
 if type(d.get('allowDownload',True)) is not bool:fail('Quyền tải đề chưa hợp lệ.')
 if d.get('due'):parse_date(d['due'])
 try:d['reminder']=normalize_reminder(d.get('reminder'),d.get('opensAt'),d.get('due'),d.get('bankOnly',False))
 except ValueError as error:fail(str(error))
 if d['type'] in ['quiz','mixed']:
  qs=d.get('questions')
  if not isinstance(qs,list) or not 1<=len(qs)<=100:fail('Cần từ 1 đến 100 câu hỏi.')
  for q in qs:validate_auto_question(q)
 else:d['questions']=[]
 essays=d.get('essays',[])
 if not isinstance(essays,list) or len(essays)>100:fail('Tối đa 100 câu tự luận.')
 for q in essays:
  if not isinstance(q,dict):fail('Câu tự luận chưa hợp lệ.')
  text(q.get('text'),2000)
  q['type']='essay'
 if d['type']=='mixed' and not essays:fail('Đề kết hợp cần câu tự luận.')
 scale=d.get('gradingScale',10)
 if type(scale) not in [int,float] or not math.isfinite(scale) or not 0<scale<=1000:fail('Thang điểm phải lớn hơn 0 và không vượt quá 1000.')
 d['gradingScale']=scale
 if d.get('composed'):
  all_q=d['questions']+essays
  if not 1<=len(all_q)<=100:fail('Đề cần từ 1 đến 100 câu hỏi.')
  for q in all_q:
   if type(q.get('points')) not in [int,float] or not math.isfinite(q['points']) or not 0<q['points']<=scale:fail('Điểm mỗi câu phải lớn hơn 0 và không vượt quá thang điểm đã chọn.')
   q['topic']=text(q.get('topic'),200);q['level']=text(q.get('level'),100)
   q['outcome']=text(q.get('outcome',''),2000,False)
   if q['level'] not in ['Nhận biết','Thông hiểu','Vận dụng','Vận dụng cao']:fail('Mức độ không hợp lệ.')
  if abs(sum(q['points'] for q in all_q)-scale)>0.001:fail('Tổng điểm đề phải bằng thang điểm đã chọn ('+str(scale)+').')
 if d.get('opensAt'):parse_date(d['opensAt'])
 if d.get('opensAt') and d.get('due') and parse_date(d['opensAt'])>=parse_date(d['due']):fail('Giờ kết thúc phải sau giờ bắt đầu.')
 if type(d.get('maxAttempts',1)) is not int or not 0<=d.get('maxAttempts',1)<=100:fail('Số lần làm bài từ 1–100 hoặc 0 để không giới hạn.')
 if d.get('minutes') is not None and (type(d['minutes']) is not int or not 1<=d['minutes']<=300):fail('Thời gian cần từ 1 đến 300 phút.')
 if d.get('grade') is not None and str(d['grade']) not in [str(i) for i in range(1,13)]:fail('Khối lớp không hợp lệ.')
 if d.get('tfScoring','progressive') not in ['progressive','equal']:fail('Cách chấm Đúng / Sai không hợp lệ.')
 d['includeMatrix']=bool(d.get('includeMatrix',False))
 validate_variants(d)
 if d.get('subjectCode') is not None and not re.fullmatch(r'\d{2}',str(d['subjectCode'])):fail('Mã môn cần đúng 2 chữ số.')
 d.pop('file',None)

def exam_upload(file):
 if not file or not file.filename:fail('Hãy chọn đề từ máy.')
 raw=file.stream.read(5*1024*1024+1)
 if not raw or len(raw)>5*1024*1024:fail('Tệp phải có nội dung, tối đa 5 MB.')
 ext=Path(file.filename).suffix.lower();preview=''
 allowed={'.pdf':'application/pdf','.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document','.txt':'text/plain','.md':'text/markdown'}
 if ext not in allowed:fail('Hỗ trợ PDF, Word .docx, TXT và Markdown. File .doc cần lưu lại thành .docx; JSON nhập thành câu hỏi theo mẫu.')
 if ext=='.pdf' and not raw.startswith(b'%PDF-'):fail('Nội dung không phải tệp PDF hợp lệ.')
 if ext=='.docx':
  try:
   from xml.etree import ElementTree as ET
   with zipfile.ZipFile(io.BytesIO(raw)) as z:
    if len(z.infolist())>2000 or sum(i.file_size for i in z.infolist())>20*1024*1024:fail('File Word sau giải nén quá lớn.')
    if '[Content_Types].xml' not in z.namelist() or 'word/document.xml' not in z.namelist() or any('vbaProject' in n for n in z.namelist()):fail('Cần file Word .docx không chứa macro.')
    for relation_file in (n for n in z.namelist() if n.endswith('.rels')):
     relations=ET.fromstring(z.read(relation_file))
     if any(r.get('TargetMode')=='External' and not r.get('Type','').endswith('/hyperlink') for r in relations):fail('Word có hình ảnh hoặc dữ liệu liên kết ngoài. Hãy nhúng nội dung vào file trước khi tải.')
    root=ET.fromstring(z.read('word/document.xml'))
    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    preview='\n'.join(''.join(n.text or '' for n in paragraph.iter() if n.tag.endswith('}t')) for paragraph in root.findall('.//w:p',ns))[:20000]
  except AppError:raise
  except Exception:fail('Không đọc được Word. Hãy kiểm tra tệp .docx không có mật khẩu.')
 if ext in ['.txt','.md']:
  try:preview=raw.decode('utf-8-sig')
  except UnicodeDecodeError:fail('File văn bản cần mã hóa UTF-8.')
  if '\x00' in preview:fail('File không phải văn bản hợp lệ.')
  preview=preview[:20000]
 name=secure_filename(file.filename) or 'de-thi'+ext
 if ext=='.docx':
  try:raw=convert_docx_to_pdf(raw)
  except ConversionError as error:fail(str(error),503)
  name=str(Path(name).with_suffix('.pdf'));ext='.pdf';preview=''
 return {'name':name,'mime':allowed[ext],'content':raw,'size':len(raw),'preview':preview}
def outline_data(p):
 if not isinstance(p,dict):fail('Đề cương chưa hợp lệ.')
 title=text(p.get('title'),200);grade=str(p.get('grade',''))
 if grade not in [str(i) for i in range(1,13)]:fail('Chọn khối lớp từ 1 đến 12.')
 sections=p.get('sections')
 if not isinstance(sections,list) or not 1<=len(sections)<=50:fail('Đề cương cần từ 1 đến 50 chủ đề.')
 out=[]
 for section in sections:
  if not isinstance(section,dict):fail('Chủ đề chưa hợp lệ.')
  value={'topic':text(section.get('topic'),200)}
  for k in ['heading','chapter','lesson']:value[k]=text(section.get(k,''),200,False)
  for k in ['objectives','theory','exercises']:value[k]=text(section.get(k,''),10000,False)
  if not any(value[k] for k in ['objectives','theory','exercises']):fail('Mỗi chủ đề cần nội dung ôn tập hoặc bài tập.')
  out.append(value)
 if sum(len(v) for a in out for v in a.values())>100000:fail('Đề cương quá dài; hãy tách thành nhiều phần.')
 matrix=p.get('sourceMatrix',[])
 if not isinstance(matrix,list) or len(matrix)>100:fail('Ma trận nguồn không hợp lệ.')
 cleaned=[]
 for r in matrix:
  if not isinstance(r,dict) or r.get('type') not in ['quiz','truefalse','short','essay']:fail('Dạng câu trong ma trận không hợp lệ.')
  counts=r.get('counts')
  if not isinstance(counts,list) or len(counts)!=4 or any(type(n) is not int or not 0<=n<=100 for n in counts):fail('Phân bố ma trận không hợp lệ.')
  points=r.get('points',0)
  if type(points) not in [int,float] or not math.isfinite(points) or not 0<=points<=10:fail('Điểm ma trận không hợp lệ.')
  cleaned.append(dict(type=r['type'],topic=text(r.get('topic'),200),counts=counts,count=sum(counts),points=points))
 return dict(title=title,grade=grade,body=text(p.get('body',''),10000,False),sections=out,published=p.get('published') is True,inLibrary=p.get('inLibrary',True) is True,requirements=text(p.get('requirements',''),10000,False),sourceMatrix=cleaned)

def password(v):
 if not isinstance(v,str) or not 6<=len(v)<=200:fail('Mật khẩu cần từ 6 đến 200 ký tự.')
 return generate_password_hash(v)
def username(v):
 v=text(v,60).lower()
 if not re.fullmatch(r'[a-z0-9_.-]{3,60}',v):fail('Tên đăng nhập cần 3–60 chữ không dấu, số, dấu chấm, gạch dưới hoặc gạch nối.')
 return v
def uid():return secrets.token_hex(16)
def now():return datetime.now(timezone.utc).isoformat()
def parse_date(value):
 try:return datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()
 except (ValueError,AttributeError,TypeError):fail('Ngày giờ chưa hợp lệ.')
def parse_due(value):
 due_value=str(value or '').strip()
 timestamp=parse_date(due_value)
 if re.fullmatch(r'\d{4}-\d{2}-\d{2}',due_value) or re.fullmatch(r'\d{4}-\d{2}-\d{2}T00:00:00(?:\.0+)?(?:Z|\+00:00)?',due_value):
  timestamp+=86400-1
 return timestamp

def may_teach(m,c):return not m['disabled'] and (m['role']=='admin' or (m['role']=='teacher' and c['teacher_id']==m['id']))
def public_member(m):return {k:v for k,v in m.items() if k!='password_hash'}

def normalized(v):return ''.join(c for c in unicodedata.normalize('NFD',str(v).lower().replace('đ','d')) if not unicodedata.combining(c)).strip()
def roster_students(values):
 if not isinstance(values,list) or not 1<=len(values)<=500:fail('Danh sách cần từ 1 đến 500 học sinh.')
 result=[];seen=set()
 for i,v in enumerate(values,1):
  if not isinstance(v,dict):fail('Dòng học sinh chưa hợp lệ.')
  code=username(v.get('code'));name=text(v.get('name'),200)
  if code in seen:fail(f'Dòng {i}: trùng mã học sinh {code}.')
  seen.add(code);result.append({'code':code,'name':name})
 return result

def parse_roster(upload):
 from openpyxl import load_workbook
 if not upload:fail('Hãy chọn file Excel .xlsx.')
 if not upload.filename.lower().endswith('.xlsx'):fail('Hỗ trợ Excel .xlsx. Với file .xls, hãy lưu thành .xlsx trước.')
 raw=upload.read()
 try:
  with zipfile.ZipFile(io.BytesIO(raw)) as z:
   if sum(x.file_size for x in z.infolist())>40*1024*1024:fail('File Excel sau giải nén quá lớn.')
  wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
 except AppError:raise
 except Exception:fail('Không đọc được file Excel. Hãy kiểm tra file .xlsx không có mật khẩu.')
 result=[];errors=[];seen=set();found=False
 try:
  for sheet in wb:
   header=None
   for line,row in enumerate(sheet.iter_rows(max_row=min(sheet.max_row or 0,2000),max_col=50,values_only=True),1):
    cells=[normalized(v or '') for v in row]
    if header is None:
     code=next((i for i,v in enumerate(cells) if v in ['ma hoc sinh','ma hs','ma dinh danh bo gd&dt','ma dinh danh','sbd','ten dang nhap']),None)
     name=next((i for i,v in enumerate(cells) if v in ['ho va ten','ho ten','ho va ten hoc sinh']),None)
     if code is not None and name is not None:header=(code,name);found=True
     continue
    code_value=row[header[0]];name_value=row[header[1]]
    if not code_value and not name_value:continue
    # Skip the second header line and footer summaries in Ministry grade exports.
    if not code_value and (not row[0] or not str(row[0]).strip().isdigit()):continue
    code=str(int(code_value)) if isinstance(code_value,(int,float)) and float(code_value).is_integer() else str(code_value or '').strip()
    try:
     item=roster_students([{'code':code,'name':str(name_value or '')}])[0]
     if item['code'] in seen:fail('Trùng mã học sinh trong file.')
     seen.add(item['code']);result.append(item)
    except AppError as e:errors.append(f'{sheet.title}, dòng {line}: {e.message}')
    if len(result)>500:fail('Mỗi lần tải tối đa 500 học sinh.')
   if header and (sheet.max_row or 0)>2000:errors.append(f'{sheet.title}: bảng vượt quá 2000 dòng, hãy tách file.')
 finally:wb.close()
 if not found:fail('Không tìm thấy cột Mã định danh Bộ GD&ĐT / Mã học sinh và Họ và tên trong 50 cột đầu.')
 if not result and not errors:fail('Không có học sinh trong file.')
 return result,errors

def create_app(config=None):
 app=Flask(__name__,static_folder='static',static_url_path='/static');app.config.update(MAX_CONTENT_LENGTH=26*1024*1024,SECRET_KEY=os.getenv('SECRET_KEY'),DATABASE_URL=os.getenv('DATABASE_URL'),ADMIN_SETUP_TOKEN=os.getenv('ADMIN_SETUP_TOKEN'),SESSION_SECONDS=43200,TESTING=False)
 if config:app.config.update(config)
 if not app.config['SECRET_KEY'] or len(app.config['SECRET_KEY'])<32:raise RuntimeError('Configure SECRET_KEY (at least 32 characters).')
 url=app.config['DATABASE_URL']
 if not url:raise RuntimeError('Configure DATABASE_URL for a separate persistent school database.')
 if url.startswith('postgres://'):url='postgresql+psycopg://'+url[len('postgres://'):]
 elif url.startswith('postgresql://'):url='postgresql+psycopg://'+url[len('postgresql://'):]
 engine=create_engine(url,pool_pre_ping=True,**({'connect_args':{'check_same_thread':False}} if url.startswith('sqlite') else {'pool_size':5,'max_overflow':5}))
 app.extensions['school_engine']=engine
 def run_assignment_reminders(db,now=None):return process_reminders(db,records,courses,enrollments,members,submissions,now)
 app.extensions['assignment_reminders']=run_assignment_reminders
 if engine.dialect.name=='postgresql':
  with engine.begin() as conn:
   conn.execute(sql_text('SELECT pg_advisory_xact_lock(719246830)'))
   metadata.create_all(conn)
   secure_postgres_tables(conn,metadata)
 else:metadata.create_all(engine)
 app.wsgi_app=ProxyFix(app.wsgi_app,x_for=1,x_proto=1,x_host=0)
 cookie='school_session'
 def one(table,where):return g.db.execute(select(table).where(where)).mappings().first()
 def rows(table):return [dict(x) for x in g.db.execute(select(table)).mappings()]
 def import_roster(cid,students):
  if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246854)'))
  credentials=[]
  for st in roster_students(students):
   existing=one(members,members.c.username==st['code'])
   if existing:
    if existing['role']!='student' or existing['disabled'] or normalized(existing['name'])!=normalized(st['name']):fail(f"Mã {st['code']} đã thuộc tài khoản khác hoặc bị khóa. Hãy kiểm tra trước khi duyệt.",409)
    mid=existing['id'];pw='';note='Tài khoản đã có: giữ mật khẩu hiện tại'
   else:
    mid=uid();pw=''.join(secrets.choice('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-') for _ in range(6));hashed=password(pw);note='Tài khoản mới'
    g.db.execute(insert(members).values(id=mid,username=st['code'],password_hash=hashed,name=st['name'],email='',role='student',disabled=0));remember_issued_password(mid,pw,hashed)
   where=and_(enrollments.c.course_id==cid,enrollments.c.member_id==mid)
   if not one(enrollments,where):g.db.execute(insert(enrollments).values(course_id=cid,member_id=mid))
   reactivate_removed_student(cid,mid)
   credentials.append({'name':st['name'],'username':st['code'],'password':pw,'note':note})
  return credentials
 def stored_file_bytes():return sum(g.db.execute(select(func.coalesce(func.sum(t.c.size),0))).scalar_one() for t in [library_files,exam_files,submission_files,exam_resources])
 def drive_client_config():
  return (os.getenv('GOOGLE_DRIVE_CLIENT_ID','').strip(),os.getenv('GOOGLE_DRIVE_CLIENT_SECRET','').strip())
 def drive_token_fernet(secret):
  from cryptography.fernet import Fernet
  key=base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
  return Fernet(key)
 def drive_refresh_token():
  row=one(integrations,integrations.c.id=='google_drive_refresh_token')
  if not row:return ''
  from cryptography.fernet import InvalidToken
  configured=os.getenv('GOOGLE_DRIVE_TOKEN_KEY','').strip()
  primary=drive_token_fernet(configured or app.config['SECRET_KEY'])
  try:return primary.decrypt(row['value'].encode()).decode()
  except (InvalidToken,ValueError):
   if not configured:fail('Không giải mã được kết nối Google Drive. Hãy kiểm tra SECRET_KEY hoặc kết nối lại.',503)
   try:refresh=drive_token_fernet(app.config['SECRET_KEY']).decrypt(row['value'].encode()).decode()
   except (InvalidToken,ValueError):fail('Không giải mã được kết nối Google Drive. Hãy kiểm tra GOOGLE_DRIVE_TOKEN_KEY hoặc kết nối lại.',503)
   encrypted=primary.encrypt(refresh.encode()).decode()
   g.db.execute(update(integrations).where(integrations.c.id=='google_drive_refresh_token').values(value=encrypted,updated_at=now()))
   return refresh
 def drive_access_token():
  refresh=drive_refresh_token();client_id,client_secret=drive_client_config()
  if not refresh or not client_id or not client_secret:fail('Chưa kết nối Google Drive. Quản trị viên cần hoàn tất kết nối Drive.',503)
  try:return drive_refresh_access_token(refresh,client_id,client_secret)
  except DriveError as error:fail('Google Drive không cấp quyền truy cập: '+str(error),503)
 def use_exam_object_storage(uploaded=None):
  # Every PDF, regardless of size, is stored in private Google Drive.
  if uploaded is None or uploaded.get('mime')!='application/pdf':return ''
  if not os.getenv('GOOGLE_DRIVE_FOLDER_ID','').strip():fail('Chưa cấu hình thư mục Google Drive đích.',503)
  if not drive_refresh_token():fail('Chưa kết nối Google Drive. Quản trị viên hãy hoàn tất kết nối trước khi tải PDF lên.',503)
  return 'drive'
 def save_exam_object(record_id,slot,uploaded):
  provider=use_exam_object_storage(uploaded)
  if provider=='drive':
   try:
    info=drive_upload_file(drive_access_token(),uploaded['name'],uploaded['mime'],uploaded['content'],os.getenv('GOOGLE_DRIVE_FOLDER_ID','').strip())
   except DriveError as error:fail('Không tải được tệp lên Google Drive: '+str(error),503)
   key='gdrive:'+info['id']
  else:
   key=f"school-exams/{record_id}/{slot}/{uid()}-{uploaded['name']}"
   r2_put_object(key,uploaded['content'],uploaded['mime'])
  if provider:g.external_uploads.append(key)
  return dict(id=uid(),record_id=record_id,slot=slot,storage_key=key,name=uploaded['name'],mime=uploaded['mime'],size=uploaded['size'])
 def send_external_exam_object(record_id,slot,inline=False):
  f=one(exam_object_files,and_(exam_object_files.c.record_id==record_id,exam_object_files.c.slot==slot))
  if not f:return None
  try:
   if f['storage_key'].startswith('gdrive:'):content=drive_download_file(drive_access_token(),f['storage_key'][7:])
   else:content=r2_get_object_bytes(f['storage_key'])
  except DriveError as error:fail('Không đọc được tệp đề từ kho lưu trữ: '+str(error),503)
  return send_file(io.BytesIO(content),mimetype=f['mime'],download_name=f['name'],as_attachment=not inline,max_age=0)
 def delete_external_exam_object(storage_key):
  if storage_key.startswith('gdrive:'):drive_delete_file(drive_access_token(),storage_key[7:])
  else:r2_delete_object(storage_key)
 def schedule_external_delete(storage_key):
  if storage_key:g.external_deletes.append(storage_key)
 def origin():
  if request.headers.get('Origin')!=request.host_url.rstrip('/'):fail('Nguồn yêu cầu không hợp lệ.',403)
 def body():
  if not request.is_json:fail('Yêu cầu JSON.',415)
  p=request.get_json(silent=True)
  if not isinstance(p,dict):fail('Nội dung chưa hợp lệ.')
  return p
 def admin():
  if g.member['role']!='admin':fail('Chỉ quản trị viên được thao tác.',403)
 def get_course(cid):
  c=one(courses,courses.c.id==text(cid))
  if not c:fail('Không tìm thấy lớp / môn.',404)
  c=dict(c);config=one(records,records.c.id=='course-config:'+c['id']);c['grade']=(json.loads(config['data']).get('grade') if config else '') or class_grade(c)
  return c
 def teach(cid):
  c=get_course(cid)
  if not may_teach(g.member,c):fail('Bạn không được phân công lớp / môn này.',403)
  return c
 def read(cid):
  c=get_course(cid)
  if not may_teach(g.member,c) and not (g.member['role']=='student' and one(enrollments,and_(enrollments.c.course_id==cid,enrollments.c.member_id==g.member['id']))):fail('Bạn không thuộc lớp / môn này.',403)
  return c
 def require_member():
  if not g.member:fail('Bạn cần đăng nhập.',401)
 def manageable_student_ids():
  if g.member['role']=='admin':return {row['id'] for row in rows(members) if row['role']=='student'}
  if g.member['role']!='teacher':fail('Chỉ giáo viên và quản trị viên được quản lý tài khoản học sinh.',403)
  owned={c['id'] for c in rows(courses) if c['teacher_id']==g.member['id']}
  return {e['member_id'] for e in rows(enrollments) if e['course_id'] in owned}
 def managed_student(mid):
  if mid not in manageable_student_ids():fail('Bạn không có quyền quản lý tài khoản học sinh này.',403)
  pupil=one(members,and_(members.c.id==mid,members.c.role=='student'))
  if not pupil:fail('Không tìm thấy học sinh.',404)
  return pupil
 def account_audit(mid,action,details=None):
  g.db.execute(insert(account_audits).values(id=uid(),actor_id=g.member['id'],student_id=mid,action=action,details=json.dumps(details or {},ensure_ascii=False),created_at=now()))
 def remember_issued_password(mid,plain,hashed):
  values=dict(encrypted_password=seal_password(app.config['SECRET_KEY'],mid,plain,hashed),hash_fingerprint=hash_fingerprint(hashed),updated_at=now(),updated_by=g.member['id'])
  if one(student_credentials,student_credentials.c.member_id==mid):g.db.execute(update(student_credentials).where(student_credentials.c.member_id==mid).values(**values))
  else:g.db.execute(insert(student_credentials).values(member_id=mid,**values))
 def issued_password(pupil):
  record=one(student_credentials,student_credentials.c.member_id==pupil['id'])
  return open_password(app.config['SECRET_KEY'],pupil['id'],record['encrypted_password'],pupil['password_hash']) if record else None
 def student_account_version(pupil):
  value=json.dumps([pupil['id'],pupil['username'],pupil['password_hash'],pupil['disabled']],separators=(',',':'))
  return hmac.new(app.config['SECRET_KEY'].encode(),('school-account-version-v1|'+value).encode(),hashlib.sha256).hexdigest()
 def rename_roster_codes(mid,old,new):
  for row in rows(rosters):
   students=json.loads(row['data']);changed=False
   for pupil in students:
    if pupil.get('code')==old:pupil['code']=new;changed=True
   if changed:g.db.execute(update(rosters).where(rosters.c.id==row['id']).values(data=json.dumps(students,ensure_ascii=False)))
  for row in rows(records):
   if row['kind']!='rosterRemoval':continue
   data=json.loads(row['data'])
   if data.get('memberId')!=mid:continue
   data['code']=new
   for backup in data.get('rosterRows',[]):
    for pupil in backup.get('students',[]):
     if pupil.get('code')==old:pupil['code']=new
   g.db.execute(update(records).where(records.c.id==row['id']).values(data=json.dumps(data,ensure_ascii=False)))
 def reactivate_removed_student(cid,mid):
  rid='removed:'+cid+':'+mid;r=one(records,records.c.id==rid)
  if r:
   d=json.loads(r['data']);d['restoredAt']=now();g.db.execute(update(records).where(records.c.id==rid).values(data=json.dumps(d,ensure_ascii=False)))
 def remove_roster_student(cid,mid):
  teach(cid);g.db.execute(select(courses).where(courses.c.id==cid).with_for_update()).first()
  pupil=one(members,and_(members.c.id==mid,members.c.role=='student'))
  where=and_(enrollments.c.course_id==cid,enrollments.c.member_id==mid)
  if not pupil or not one(enrollments,where):fail('Học sinh không còn trong lớp / môn này.',404)
  backups=[]
  for roster in g.db.execute(select(rosters).where(rosters.c.course_id==cid).with_for_update()).mappings():
   students=json.loads(roster['data']);matches=[st for st in students if st.get('code')==pupil['username']]
   if not matches:continue
   remaining=[st for st in students if st.get('code')!=pupil['username']]
   backups.append(dict(id=roster['id'],students=matches,status=roster['status']))
   g.db.execute(update(rosters).where(rosters.c.id==roster['id']).values(data=json.dumps(remaining,ensure_ascii=False),status='rejected' if not remaining and roster['status']=='pending' else roster['status']))
  data=dict(memberId=mid,name=pupil['name'],code=pupil['username'],removedAt=now(),removedBy=g.member['id'],rosterRows=backups)
  rid='removed:'+cid+':'+mid;values=dict(course_id=cid,kind='rosterRemoval',author_id=g.member['id'],created_at=now(),data=json.dumps(data,ensure_ascii=False))
  if one(records,records.c.id==rid):g.db.execute(update(records).where(records.c.id==rid).values(**values))
  else:g.db.execute(insert(records).values(id=rid,**values))
  g.db.execute(delete(enrollments).where(where))
 def restore_roster_student(rid):
  r=one(records,and_(records.c.id==rid,records.c.kind=='rosterRemoval'))
  if not r:fail('Không tìm thấy học sinh đã xóa.',404)
  assess(r);g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
  r=g.db.execute(select(records).where(records.c.id==rid).with_for_update()).mappings().first();d=json.loads(r['data'])
  if d.get('restoredAt'):fail('Học sinh đã được khôi phục.',409)
  pupil=one(members,and_(members.c.id==d['memberId'],members.c.role=='student',members.c.disabled==0))
  if not pupil:fail('Tài khoản học sinh đang khóa hoặc không tồn tại. Nhờ quản trị viên kiểm tra.',409)
  where=and_(enrollments.c.course_id==r['course_id'],enrollments.c.member_id==pupil['id'])
  if not one(enrollments,where):g.db.execute(insert(enrollments).values(course_id=r['course_id'],member_id=pupil['id']))
  for backup in d.get('rosterRows',[]):
   roster=one(rosters,and_(rosters.c.id==backup['id'],rosters.c.course_id==r['course_id']))
   if not roster:continue
   students=json.loads(roster['data'])
   for st in backup['students']:
    if not any(row.get('code')==st['code'] for row in students):students.append(st)
   status=backup['status'] if not json.loads(roster['data']) and roster['status']=='rejected' else roster['status']
   g.db.execute(update(rosters).where(rosters.c.id==roster['id']).values(data=json.dumps(students,ensure_ascii=False),status=status))
  reactivate_removed_student(r['course_id'],pupil['id'])
 def staff_course(cid):
  c=get_course(cid)
  if g.member['role'] not in ['teacher','admin']:fail('Chỉ giáo viên được giao đề.',403)
  return c
 def sync_exam_questions_to_bank(cid,author_id,exam_id,exam_title,data,require_classification=False):
  course=get_course(cid);subject=course['subject']
  all_questions=(data.get('questions') or [])+(data.get('essays') or [])
  existing=[r for r in rows(records) if r['kind']=='questionBank']
  def atom(value):return normalized(' '.join(str(value or '').split()))
  def order_number(value):
   try:return max(1,min(999,int(value or 1)))
   except (ValueError,TypeError):fail('Thứ tự chương và bài phải là số nguyên từ 1 đến 999.')
  for q in all_questions:
   if not isinstance(q,dict):continue
   q['grade']=str(q.get('grade') or data.get('grade') or course.get('grade') or '').strip()
   q['subject']=text(str(q.get('subject') or data.get('subject') or subject),120)
   q['curriculum']=text(str(q.get('curriculum') or data.get('curriculum') or 'GDPT 2018'),160)
   q['textbook']=text(str(q.get('textbook') or data.get('textbook') or ''),160,False)
   q['chapter']=text(str(q.get('chapter') or data.get('chapter') or ''),160,False)
   q['lesson']=text(str(q.get('lesson') or data.get('lesson') or ''),160,False)
   q['chapterOrder']=max(1,min(999,order_number(q.get('chapterOrder') or data.get('chapterOrder'))))
   q['lessonOrder']=max(1,min(999,order_number(q.get('lessonOrder') or data.get('lessonOrder'))))
   required=[q['grade'],q['subject'],q['curriculum'],q['chapter'],q['lesson']]
   if require_classification and q['grade'] not in ['10','11','12']:fail('Ngân hàng câu hỏi của website nhà trường chỉ nhận khối THPT: lớp 10, 11 và 12.')
   if require_classification and not all(required):fail('Mỗi câu hỏi cần đủ khối, môn học, chương trình, chương và bài trước khi lưu.')
   if not all(required) or not str(q.get('text') or '').strip():continue
   if not q.get('level') and require_classification:fail('Mỗi câu hỏi cần chọn mức độ nhận thức.')
   qtype=q.get('type') or ('essay' if q in (data.get('essays') or []) else 'quiz')
   key_data={'grade':atom(q['grade']),'subject':atom(q['subject']),'curriculum':atom(q['curriculum']),'textbook':atom(q['textbook']),'chapter':atom(q['chapter']),'lesson':atom(q['lesson']),'type':atom(qtype),'text':atom(q.get('text')),'answers':[atom(v) for v in (q.get('answers') or [])],'correct':q.get('correct',q.get('answer',''))}
   bank_key=json.dumps(key_data,sort_keys=True,ensure_ascii=False)
   old=None;bank_id=str(q.get('bankId') or '')
   if bank_id:
    candidate=one(records,and_(records.c.id==bank_id,records.c.kind=='questionBank'))
    if candidate and candidate['author_id']==author_id:old=candidate
   if old is None:
    for candidate in existing:
     candidate_data=json.loads(candidate['data'])
     if candidate_data.get('_bankKey')==bank_key:
      old=candidate
      break
   stamp=now()
   if old:
    bank_id=old['id'];old_data=json.loads(old['data'])
    if old['author_id']==author_id:
     entry={**old_data,**q,'type':qtype,'id':bank_id,'bankId':bank_id,'ownerId':author_id,'sourceExamId':exam_id,'sourceExamTitle':exam_title,'_bankKey':bank_key,'createdAt':old_data.get('createdAt') or stamp,'updatedAt':stamp}
     g.db.execute(update(records).where(records.c.id==bank_id).values(data=json.dumps(entry,ensure_ascii=False)))
    q['bankId']=bank_id
   else:
    bank_id=uid();entry={**q,'type':qtype,'id':bank_id,'bankId':bank_id,'ownerId':author_id,'sourceExamId':exam_id,'sourceExamTitle':exam_title,'_bankKey':bank_key,'createdAt':stamp,'updatedAt':stamp}
    row={'id':bank_id,'course_id':cid,'kind':'questionBank','author_id':author_id,'data':json.dumps(entry,ensure_ascii=False),'created_at':stamp}
    g.db.execute(insert(records).values(**row));existing.append(row);q['bankId']=bank_id
 def assess(r):
  c=get_course(r['course_id'])
  if not may_teach(g.member,c):fail('Bạn không có quyền quản lý bài giao này.',403)
  return c
 def source_record(r):
  d=json.loads(r['data']);sid=d.get('bankSourceId') or r['id']
  root=one(records,records.c.id==sid)
  if not root:fail('Không tìm thấy đề gốc.',404)
  return root
 def own_source(r):
  root=source_record(r)
  if not may_teach(g.member,get_course(root['course_id'])):fail('Bạn không được phân công lớp / môn chứa đề gốc này.',403)
  if g.member['role']!='admin' and (g.member['role']!='teacher' or root['author_id']!=g.member['id']):fail('Chỉ tác giả được sửa hoặc xóa đề gốc.',403)
  return root
 def exam_read(r):
  if g.member['role'] in ['teacher','admin']:
   c=get_course(r['course_id'])
   if not may_teach(g.member,c):fail('Bạn không được phân công lớp / môn này.',403)
   return c
  c=read(r['course_id'])
  if json.loads(r['data']).get('bankOnly'):fail('Đề chưa được giao cho lớp.',403)
  if not matches_grade(json.loads(r['data']),c):fail('Đề không thuộc khối lớp của bạn.',403)
  return c
 def copy_exam_data(data,rid):
  import copy
  d=copy.deepcopy(data);d.pop('_reminderSent',None)
  if d.get('file'):d['file']['url']='/api/exams/'+rid+'/file'
  for v in d.get('variants',[]):
   if v.get('file'):v['file']['url']='/api/exams/'+rid+'/files/'+v['code']
  for kind,f in d.get('resources',{}).items():f['url']='/api/exams/'+rid+'/resources/'+kind
  return d
 def propagate_source_metadata(root_id,fields):
  for row in rows(records):
   if row['kind']!='assignment' or row['id']==root_id or json.loads(row['data']).get('bankSourceId')!=root_id:continue
   row=g.db.execute(select(records).where(records.c.id==row['id']).with_for_update()).mappings().first();data=json.loads(row['data']);data.update(fields);data=copy_exam_data(data,row['id']);g.db.execute(update(records).where(records.c.id==row['id']).values(data=json.dumps(data,ensure_ascii=False)))
 def score_updated(data,variant,answers):
  qs=variant.get('questions',[])
  if not isinstance(answers,list) or len(answers)!=len(qs):raise ValueError('Bài nộp cũ không khớp cấu trúc câu hỏi.')
  earned=sum(auto_question_score(q,answers[i],data.get('tfScoring','progressive'),bool(data.get('composed'))) for i,q in enumerate(qs))
  return round(earned if data.get('composed') else earned/len(qs)*10,2)
 def ratekeys(user):
  return [('ip:'+request.remote_addr,30),('user:'+user,10)]
 def check_rate(user):
  for key,threshold in ratekeys(user):
   r=one(limits,limits.c.key==hashlib.sha256(key.encode()).hexdigest())
   if r and r['expires_at']>int(time.time()) and r['failures']>=threshold:fail('Thử đăng nhập quá nhiều lần. Vui lòng chờ 15 phút.',429)
 def record_failure(user):
  # Atomic increment for both PostgreSQL and SQLite, including concurrent workers.
  for key,_ in ratekeys(user):
   key=hashlib.sha256(key.encode()).hexdigest();ts=int(time.time());r=one(limits,limits.c.key==key)
   if r and r['expires_at']>ts:g.db.execute(update(limits).where(limits.c.key==key).values(failures=limits.c.failures+1))
   elif r:g.db.execute(update(limits).where(limits.c.key==key).values(failures=1,expires_at=ts+900))
   else:
    dialect=engine.dialect.name
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sq_insert
    ins=(pg_insert if dialect=='postgresql' else sq_insert)(limits).values(key=key,failures=1,expires_at=ts+900)
    g.db.execute(ins.on_conflict_do_update(index_elements=['key'],set_={'failures':limits.c.failures+1}))
  g.db.commit()
 def sign_in(m):
  token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32);ts=int(time.time())
  g.db.execute(delete(sessions).where(sessions.c.expires_at<ts));g.db.execute(insert(sessions).values(token_hash=hashlib.sha256(token.encode()).hexdigest(),member_id=m['id'],csrf=csrf,expires_at=ts+app.config['SESSION_SECONDS']))
  res=jsonify(ok=True);res.set_cookie(cookie,token,httponly=True,secure=not app.config['TESTING'],samesite='Lax',max_age=app.config['SESSION_SECONDS'],path='/');return res
 @app.before_request
 def before():
  if not request.path.startswith('/api/') and request.path!='/healthz':return
  g.db=engine.connect();g.member=None;g.auth=None;g.external_uploads=[];g.external_deletes=[]
  if request.path in ['/api/school','/api/login','/api/setup','/api/teacher-registration'] and (request.content_length or 0)>160000:fail('Nội dung quá lớn.',413)
  token=request.cookies.get(cookie)
  if token:
   sess=one(sessions,and_(sessions.c.token_hash==hashlib.sha256(token.encode()).hexdigest(),sessions.c.expires_at>int(time.time())))
   if sess:
    m=one(members,and_(members.c.id==sess['member_id'],members.c.disabled==0))
    if m:g.member=m;g.auth=sess
  if request.method=='POST':
   origin()
   if request.path not in ['/api/login','/api/setup','/api/teacher-registration']:
    require_member()
    if not hmac.compare_digest(request.headers.get('X-CSRF-Token',''),g.auth['csrf']):fail('Phiên xác thực không hợp lệ. Hãy tải lại trang.',403)
 @app.after_request
 def after(res):
  if hasattr(g,'db'):
   if res.status_code<400:
    try:
     g.db.commit()
     for key in g.external_deletes:
      try:delete_external_exam_object(key)
      except Exception:logging.exception('External exam object cleanup failed; orphaned object key=%s',key)
     g.external_uploads.clear()
    except Exception:
     g.db.rollback()
     for key in g.external_uploads:
      try:delete_external_exam_object(key)
      except Exception:logging.exception('External exam upload rollback cleanup failed; orphaned object key=%s',key)
     raise
   else:
    g.db.rollback()
    for key in g.external_uploads:
     try:delete_external_exam_object(key)
     except Exception:logging.exception('External exam upload rollback cleanup failed; orphaned object key=%s',key)
  res.headers['X-Content-Type-Options']='nosniff';res.headers['Referrer-Policy']='same-origin';res.headers['X-Frame-Options']='DENY'
  res.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; frame-src 'self' blob:; base-uri 'self'; form-action 'self'"
  if request.path.startswith(('/api/exams/','/api/submissions/')) and request.args.get('preview')=='1' and res.mimetype=='application/pdf':
   res.headers['X-Frame-Options']='SAMEORIGIN';res.headers['Content-Security-Policy']="default-src 'none'; frame-ancestors 'self'"
  if request.path=='/api/teacher-tools/function-lab' and res.status_code==200:
   res.headers['X-Frame-Options']='SAMEORIGIN'
   res.headers['Content-Security-Policy']="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'; sandbox allow-scripts allow-downloads"
  if request.path=='/so-ke-hoach' and res.status_code==200:
   res.headers['X-Frame-Options']='SAMEORIGIN'
   res.headers['Content-Security-Policy']="default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; worker-src 'self' blob: https://cdnjs.cloudflare.com; frame-ancestors 'self'; frame-src 'self' blob:; base-uri 'self'; form-action 'self'"
  if request.path.startswith('/api/'):res.headers['Cache-Control']='no-store'
  return res
 @app.teardown_request
 def close(_):
  if hasattr(g,'db'):g.db.close()
 @app.errorhandler(AppError)
 def app_error(e):return jsonify(error=e.message),e.status
 @app.errorhandler(IntegrityError)
 def conflict(_):return jsonify(error='Tên đăng nhập, ghi danh hoặc bài nộp đã tồn tại.'),409
 @app.errorhandler(413)
 def too_large(_):return jsonify(error='Nội dung quá lớn.'),413
 @app.errorhandler(500)
 def generic(_):return jsonify(error='Máy chủ gặp lỗi. Vui lòng thử lại.'),500
 @app.post('/internal/convert-document')
 def internal_document_conversion():
  expected=os.getenv('DOCUMENT_CONVERTER_KEY','')
  if len(expected)<32:return jsonify(error='Bộ chuyển tài liệu chưa được cấu hình.'),503
  if not hmac.compare_digest(request.headers.get('X-Converter-Token',''),expected):return jsonify(error='Không có quyền chuyển tài liệu.'),403
  if (request.content_length or 0)>11*1024*1024:return jsonify(error='Tệp tối đa 10 MB.'),413
  file=request.files.get('file')
  if not file or not file.filename:return jsonify(error='Chọn tài liệu Word hoặc PowerPoint.'),400
  extension=Path(file.filename).suffix.lower()
  if extension not in ['.doc','.docx','.ppt','.pptx']:return jsonify(error='Hỗ trợ DOC/DOCX/PPT/PPTX.'),400
  raw=file.read(10*1024*1024+1)
  if not raw or len(raw)>10*1024*1024:return jsonify(error='Tệp tối đa 10 MB.'),413
  if extension in ['.docx','.pptx']:
   try:
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
     entry='word/document.xml' if extension=='.docx' else 'ppt/presentation.xml'
     if entry not in archive.namelist() or len(archive.infolist())>5000 or sum(f.file_size for f in archive.infolist())>80*1024*1024:raise ValueError()
   except (zipfile.BadZipFile,ValueError):return jsonify(error='Tài liệu Office không hợp lệ hoặc quá lớn sau giải nén.'),400
  elif not raw.startswith(bytes.fromhex('D0CF11E0A1B11AE1')):return jsonify(error='Tài liệu Office cũ không hợp lệ.'),400
  try:converted=convert_office_to_pdf(raw,extension)
  except ConversionError as error:return jsonify(error=str(error)),400
  response=send_file(io.BytesIO(converted),mimetype='application/pdf',as_attachment=True,download_name='tai-lieu.pdf',max_age=0);response.headers['Cache-Control']='no-store';return response
 @app.get('/api/teacher-tools/function-lab')
 def teacher_function_lab():
  require_member()
  if g.member['role'] not in ['teacher','admin']:fail('Chỉ giáo viên và quản trị viên sử dụng tiện ích này.',403)
  return app.response_class((Path(__file__).parent/'teacher_tools'/'function_lab.html').read_text(encoding='utf-8'),mimetype='text/html')
 @app.get('/healthz')
 def health():g.db.execute(select(1));return jsonify(status='ok')
 @app.get('/api/auth')
 def auth():return jsonify(csrf=g.auth['csrf'] if g.auth else '',setupNeeded=not bool(one(members,members.c.role=='admin')))
 @app.post('/api/setup')
 def setup():
  if one(members,members.c.role=='admin'):fail('Quản trị viên đã được thiết lập.',409)
  p=body();check_rate('setup');expected=app.config.get('ADMIN_SETUP_TOKEN') or ''
  if len(expected)<24 or not hmac.compare_digest(str(p.get('setupToken','')),expected):record_failure('setup');fail('Mã thiết lập không đúng.',403)
  m={'id':'school-owner','username':username(p.get('username')),'password_hash':password(p.get('password')),'name':text(p.get('name')),'email':None,'role':'admin','disabled':0};g.db.execute(insert(members).values(**m));return sign_in(m)
 @app.post('/api/teacher-registration')
 def register_teacher():
  if not one(members,members.c.role=='admin'):fail('Nhà trường chưa được thiết lập.',409)
  p=body();u=username(p.get('username'));key='teacher-registration:'+u;check_rate(key);record_failure(key)
  name=text(p.get('name'));email=text(p.get('email',''),200,False)
  if email and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email):fail('Email chưa hợp lệ.')
  hashed=password(p.get('password'))
  if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246853)'))
  if one(members,members.c.username==u):fail('Tên đăng nhập không khả dụng. Hãy chọn tên khác.',409)
  existing=one(teacher_registrations,teacher_registrations.c.username==u)
  if existing and existing['status']!='rejected':fail('Đăng ký này đang chờ duyệt hoặc đã được xử lý.',409)
  data=dict(username=u,name=name,email=email,password_hash=hashed,status='pending',created_at=now(),reviewed_at=None,reviewed_by=None,member_id=None)
  if existing:g.db.execute(update(teacher_registrations).where(teacher_registrations.c.id==existing['id']).values(**data))
  else:g.db.execute(insert(teacher_registrations).values(id=uid(),**data))
  return jsonify(ok=True,message='Đã gửi đăng ký giáo viên. Quản trị viên duyệt xong, thầy/cô đăng nhập bằng tài khoản đã đăng ký.')
 @app.post('/api/login')
 def login():
  p=body();u=str(p.get('username','')).strip().lower()[:200];check_rate(u);m=one(members,members.c.username==u)
  supplied=p.get('password','');valid=isinstance(supplied,str) and len(supplied)<=200
  if not m or m['disabled'] or not valid or not check_password_hash(m['password_hash'],supplied):record_failure(u);fail('Tên đăng nhập hoặc mật khẩu không đúng.',401)
  g.db.execute(delete(limits).where(limits.c.key==hashlib.sha256(('user:'+u).encode()).hexdigest()));return sign_in(m)
 @app.post('/api/logout')
 def logout():
  g.db.execute(delete(sessions).where(sessions.c.token_hash==g.auth['token_hash']));r=jsonify(ok=True);r.delete_cookie(cookie,path='/');return r
 @app.get('/api/school')
 def snapshot():
  require_member();run_assignment_reminders(g.db);m=g.member;all_rs=rows(records);all_es=rows(enrollments);all_cs=rows(courses)
  for c in all_cs:
   config=next((json.loads(r['data']) for r in all_rs if r['kind']=='courseConfig' and r['course_id']==c['id']),{});c['grade']=config.get('grade') or class_grade(c)
  cs=[c for c in all_cs if may_teach(m,c) or (m['role']=='student' and any(e['course_id']==c['id'] and e['member_id']==m['id'] for e in all_es))];ids={c['id'] for c in cs};es=[e for e in all_es if e['course_id'] in ids and (m['role']!='student' or e['member_id']==m['id'])]
  all_ms=rows(members);ms=all_ms
  if m['role']!='admin':ms=[x for x in ms if x['id']==m['id'] or any(c['teacher_id']==x['id'] for c in cs) or (m['role']=='teacher' and any(e['member_id']==x['id'] for e in es))]
  ms=[public_member(x) for x in ms]
  if m['role']!='admin':ms=[{k:v for k,v in x.items() if k not in ['email','username'] or x['id']==m['id']} for x in ms]
  all_subs=rows(submissions);clock_rows=rows(exam_clocks);attempt_rows=rows(attempt_exams);started_exams={c['assignment_id'] for c in clock_rows} if m['role']!='student' else set();submitted_ids={sub['assignment_id'] for sub in all_subs if sub['member_id']==m['id']};rs=[];removed=[];active_enrollments={(e['course_id'],e['member_id']) for e in all_es}
  for r in sorted(all_rs,key=lambda x:x['created_at'],reverse=True):
   if r['kind'] in ['library','courseConfig','questionBank'] or r['course_id'] not in ids:continue
   c=next(c for c in cs if c['id']==r['course_id']);d=json.loads(r['data'])
   if r['kind']=='assignment' and d.get('bankOnly'):continue
   if r['kind']=='rosterRemoval':
    if m['role']!='student' and not d.get('restoredAt'):removed.append({k:v for k,v in {**d,'id':r['id'],'course_id':r['course_id']}.items() if k in ['id','course_id','memberId','name','code','removedAt']})
    continue
   if r['kind'] in ['attendance','grade'] and (r['course_id'],d.get('memberId')) not in active_enrollments:continue
   if m['role']=='teacher' and not may_teach(m,c):continue
   if m['role']=='student' and r['kind']=='assignment' and not matches_grade(d,c):continue
   if m['role']=='student':
    if r['kind']=='message' and d.get('parentReminder'):continue
    if r['kind'] in ['attendance','grade','message'] and d.get('memberId') not in [m['id'],'all'] and r['author_id']!=m['id']:continue
    if r['kind']=='outline':
     if not d.get('published'):continue
     d.pop('requirements',None)
    if r['kind']=='assignment':
     d=assigned_exam(d,r['id'],m['id'])
     completed=next((json.loads(sub['data']).get('attemptCount',1) for sub in all_subs if sub['assignment_id']==r['id'] and sub['member_id']==m['id']),0)
     frozen=one(attempt_exams,and_(attempt_exams.c.assignment_id==r['id'],attempt_exams.c.member_id==m['id'],attempt_exams.c.attempt==completed+1))
     if frozen:d=json.loads(frozen['data'])
     d.pop('variants',None);d.pop('_reminderSent',None)
     if d.get('file'):d['file']['downloadAllowed']=False
     show_answers=d.get('allowViewAnswers',False) and r['id'] in submitted_ids
     if not show_answers:
      for field in ['answerNotes','answerGuide','resources']:d.pop(field,None)
     for field in ['questions','essays']:d[field]=[{k:v for k,v in q.items() if k!='outcome' and (k!='correct' or show_answers)} for q in d.get(field,[])]
     if d.get('opensAt') and time.time()<parse_date(d['opensAt']):d.update(questions=[],essays=[]);d.pop('file',None)
   if m['role']!='student' and r['kind']=='assignment':
    d['codePolicyLocked']=r['id'] in started_exams or any(sub['assignment_id']==r['id'] for sub in all_subs)
    d['monitoring']=[{'memberId':a['member_id'],'studentName':next((x['name'] for x in all_ms if x['id']==a['member_id']),'Học sinh'),'attempt':a['attempt'],**json.loads(a['data']).get('monitoring',{'fullscreenExits':0,'events':[],'autoSubmitted':False})} for a in attempt_rows if a['assignment_id']==r['id'] and json.loads(a['data']).get('monitoring')]
   rs.append({**r,'data':d})
  ss=[]
  for sub in all_subs:
   a=next((r for r in all_rs if r['id']==sub['assignment_id']),None)
   if a and (a['course_id'] in ids or m['role']=='teacher' and a['author_id']==m['id']) and (m['role']!='teacher' or a['course_id'] in ids or a['author_id']==m['id']) and (m['role']!='student' or matches_grade(json.loads(a['data']),next(c for c in all_cs if c['id']==a['course_id']))) and (a['course_id'],sub['member_id']) in active_enrollments and (m['role']!='student' or sub['member_id']==m['id']):
    sd=with_best_result(attach_attempt_times(json.loads(sub['data']),sub['created_at'],{c['attempt']:c['started_at'] for c in clock_rows if c['assignment_id']==sub['assignment_id'] and c['member_id']==sub['member_id']}),sub['created_at'])
    if m['role']=='student':
     for row in [sd]+sd.get('history',[])+([sd['bestAttempt']] if sd.get('bestAttempt') else []):
      if row.get('score') is None:row.pop('quizScore',None);row.pop('essayScore',None)
    if m['role']=='student' and not json.loads(a['data']).get('allowViewScore',True):
     sd['scoreHidden']=True
     for row in [sd]+sd.get('history',[])+sd.get('attemptScores',[])+([sd['bestAttempt']] if sd.get('bestAttempt') else []):
      row['score']=None
      for key in ['quizScore','essayScore','feedback','gradedAt','gradedBy']:row.pop(key,None)
     sd.update(bestScore=None,bestAttemptCount=None,bestSubmittedAt=None)
    ss.append({**sub,'data':sd})
  lib=[]
  for r in sorted(all_rs,key=lambda x:x['created_at'],reverse=True):
   if r['kind'] not in ['library','outline','assignment']:continue
   d=json.loads(r['data'])
   # Shared question-bank exams remain visible to teachers outside the source class; ordinary class records stay scoped.
   if m['role']=='teacher' and r['kind'] in ['library','outline'] and r['course_id'] not in ids:continue
   if m['role']=='teacher' and r['kind']=='assignment' and r['course_id'] not in ids and not d.get('bankOnly') and not d.get('bankSourceId'):continue
   if d.get('bankArchivedAt'):continue
   if r['kind']=='assignment':
    if m['role']=='student' or d.get('bankSourceId') or d.get('bankArchivedAt'):continue
    d['category']='exam'
   if r['kind']=='outline':
    if r['course_id'] not in ids or not d.get('inLibrary',True):continue
    d['category']='outline'
    if m['role']=='student':d.pop('requirements',None)
   if m['role']=='student' and (r['course_id'] not in ids or not d.get('published') or d.get('category')=='exam' and not matches_grade(d,next(c for c in all_cs if c['id']==r['course_id']))):continue
   c=next((c for c in all_cs if c['id']==r['course_id']),None)
   if c:d['subject']=c['subject']
   lib.append({**r,'data':d,'course_label':(c['name']+' · '+c['subject']) if c else 'Lớp / môn đã xóa','author_name':next((x['name'] for x in all_ms if x['id']==r['author_id']),'Giáo viên')})
  question_bank=[]
  if m['role'] in ['admin','teacher']:
   # Teachers see shared bank items only when referenced by assignments in their assigned courses.
   referenced_bank_ids=set()
   if m['role']=='teacher':
    for linked in all_rs:
     if linked['kind']!='assignment' or linked['course_id'] not in ids:continue
     linked_data=json.loads(linked['data'])
     for question_item in (linked_data.get('questions') or [])+(linked_data.get('essays') or []):
      if isinstance(question_item,dict) and question_item.get('bankId'):referenced_bank_ids.add(str(question_item['bankId']))
   for row in sorted((r for r in all_rs if r['kind']=='questionBank' and (m['role'] in ['admin','teacher'])),key=lambda x:x['created_at'],reverse=True):
    bank_data=json.loads(row['data'])
    if str(bank_data.get('grade') or '') not in ['10','11','12']:continue
    course_row=next((x for x in all_cs if x['id']==row['course_id']),None)
    question_bank.append({**row,'data':bank_data,'course_label':(course_row['name']+' · '+course_row['subject']) if course_row else 'Lớp / môn đã xóa','author_name':next((x['name'] for x in all_ms if x['id']==row['author_id']),'Giáo viên')})
  return jsonify(questionBank=question_bank,classRequests=[{**r,'data':json.loads(r['data'])} for r in rows(class_requests) if m['role']=='admin' or m['role']=='teacher' and r['author_id']==m['id']],teacherRegistrations=[{k:r[k] for k in ['id','username','name','email','status','created_at']} for r in rows(teacher_registrations) if r['status']=='pending'] if m['role']=='admin' else [],assignmentCourses=all_cs if m['role']=='admin' else cs if m['role']=='teacher' else [],me=public_member(dict(m)),removedStudents=removed,members=ms,courses=cs,enrollments=es,records=rs,submissions=ss,library=lib,rosters=[{**r,'data':json.loads(r['data'])} for r in rows(rosters) if m['role']=='admin' or (m['role']=='teacher' and r['author_id']==m['id'] and r['course_id'] in ids)])
 @app.get('/api/grades/export')
 def export_gradebook():
  from gradebook_export import build_gradebook
  state=snapshot().get_json();cid=request.args.get('courseId','all')
  try:output,name=build_gradebook(state,cid,{row['id']:row['username'] for row in rows(members)})
  except ValueError as error:fail(str(error),403)
  return send_file(output,mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',as_attachment=True,download_name=name,max_age=0)
 @app.get('/api/student-accounts')
 def student_accounts():
  require_member();allowed=manageable_student_ids();all_courses=rows(courses);owned=[c for c in all_courses if may_teach(g.member,c)];owned_ids={c['id'] for c in owned};enrolled=rows(enrollments);vault={r['member_id']:r for r in rows(student_credentials)};result=[]
  for pupil in rows(members):
   if pupil['role']!='student' or pupil['id'] not in allowed:continue
   secret=vault.get(pupil['id']);available=bool(secret and open_password(app.config['SECRET_KEY'],pupil['id'],secret['encrypted_password'],pupil['password_hash']) is not None)
   result.append({'id':pupil['id'],'name':pupil['name'],'username':pupil['username'],'disabled':pupil['disabled'],'courses':[{'id':c['id'],'name':c['name'],'subject':c['subject']} for c in owned if any(e['course_id']==c['id'] and e['member_id']==pupil['id'] for e in enrolled)],'passwordAvailable':available,'version':student_account_version(pupil),'credentialUpdatedAt':secret['updated_at'] if secret else None})
  return jsonify(students=result,courses=owned)
 @app.post('/api/student-accounts/<mid>/reveal')
 def reveal_student_account(mid):
  pupil=managed_student(mid);plain=issued_password(pupil)
  if plain is None:fail('Không đọc lại được mật khẩu cũ hoặc học sinh đã tự đổi. Hãy đặt mật khẩu mới để cấp và xuất.',409)
  account_audit(mid,'password_reveal');return jsonify(password=plain)
 @app.post('/api/student-accounts/<mid>')
 def edit_student_account(mid):
  managed_student(mid)
  # Serialize staff edits and roster imports without changing the immutable member ID.
  if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246851)'))
  # Roster approval locks courses before rosters; use the same order here.
  for cid in sorted(c['id'] for c in rows(courses)):g.db.execute(select(courses).where(courses.c.id==cid).with_for_update()).first()
  pupil=g.db.execute(select(members).where(members.c.id==mid).with_for_update()).mappings().first();managed_student(mid);p=body();new=username(p.get('username'));old=pupil['username']
  current_secret=one(student_credentials,student_credentials.c.member_id==mid)
  if 'expectedCredentialUpdatedAt' in p and p['expectedCredentialUpdatedAt']!=(current_secret['updated_at'] if current_secret else None):fail('Mật khẩu vừa được cập nhật ở phiên khác. Tải lại trước khi sửa.',409)
  if p.get('expectedUsername')!=old:fail('SBD vừa thay đổi ở phiên khác. Tải lại danh sách trước khi sửa.',409)
  if p.get('expectedName')!=pupil['name']:fail('Tên học sinh vừa thay đổi ở phiên khác. Tải lại danh sách trước khi sửa.',409)
  new_name=text(p.get('name'),200)
  if not new_name:fail('Họ tên học sinh không được để trống.')
  conflict=one(members,members.c.username==new)
  if conflict and conflict['id']!=mid:fail('SBD / tên đăng nhập này đã được sử dụng.',409)
  plain=p.get('password','');changes={}
  if not isinstance(plain,str):fail('Mật khẩu chưa hợp lệ.')
  if plain:
   hashed=password(plain);changes['password_hash']=hashed
  if new_name!=pupil['name']:changes['name']=new_name
  if new!=old:changes['username']=new;rename_roster_codes(mid,old,new)
  if changes:
   g.db.execute(update(members).where(members.c.id==mid).values(**changes));g.db.execute(delete(sessions).where(sessions.c.member_id==mid))
   if plain:remember_issued_password(mid,plain,hashed)
   account_audit(mid,'account_update',{'oldName':pupil['name'],'newName':new_name,'oldUsername':old,'newUsername':new,'passwordChanged':bool(plain)})
  return jsonify(ok=True,username=new,passwordAvailable=bool(plain) or issued_password(pupil) is not None)
 @app.post('/api/student-accounts/bulk-passwords')
 def bulk_student_passwords():
  require_member();allowed=manageable_student_ids();p=body();requested=p.get('students');replace=p.get('replaceExisting',False)
  if p.get('confirmed') is not True:fail('Xác nhận danh sách học sinh trước khi cấp mật khẩu.')
  if type(replace) is not bool:fail('Chọn cách cấp mật khẩu hợp lệ.')
  if not isinstance(requested,list) or not requested or len(requested)>500:fail('Mỗi lần chọn từ 1 đến 500 học sinh.')
  if any(not isinstance(row,dict) or not isinstance(row.get('id'),str) or not re.fullmatch(r'[a-f0-9]{64}',str(row.get('version',''))) for row in requested):fail('Tải lại danh sách tài khoản trước khi cấp mật khẩu.')
  ids=[row['id'] for row in requested]
  if len(set(ids))!=len(ids):fail('Danh sách học sinh bị trùng.')
  if any(mid not in allowed for mid in ids):fail('Có học sinh ngoài phạm vi quản lý. Chưa cấp mật khẩu nào.',403)
  if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246851)'))
  for cid in sorted(c['id'] for c in rows(courses)):g.db.execute(select(courses).where(courses.c.id==cid).with_for_update()).first()
  pupils={row['id']:row for row in g.db.execute(select(members).where(members.c.id.in_(sorted(ids))).order_by(members.c.id).with_for_update()).mappings()}
  allowed=manageable_student_ids()
  for row in requested:
   pupil=pupils.get(row['id'])
   if not pupil or pupil['role']!='student' or row['id'] not in allowed:fail('Phạm vi quản lý vừa thay đổi. Tải lại danh sách.',403)
   if not hmac.compare_digest(row['version'],student_account_version(pupil)):fail('Có tài khoản vừa được cập nhật ở phiên khác. Chưa cấp mật khẩu nào; tải lại danh sách rồi thử lại.',409)
  password_mode=p.get('passwordMode','random');common=p.get('commonPassword')
  if password_mode not in ['random','shared']:fail('Chọn mật khẩu ngẫu nhiên hoặc mật khẩu chung.')
  if password_mode=='shared' and (not isinstance(common,str) or not 6<=len(common)<=200):fail('Mật khẩu chung cần từ 6 đến 200 ký tự.')
  batch=uid();used=set();updated=[];skipped=[];alphabet='ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
  for mid in ids:
   if not replace and issued_password(pupils[mid]) is not None:skipped.append(mid);continue
   plain=common if password_mode=='shared' else ''.join(secrets.choice(alphabet) for _ in range(6))
   while password_mode=='random' and plain in used:plain=''.join(secrets.choice(alphabet) for _ in range(6))
   used.add(plain);hashed=password(plain)
   g.db.execute(update(members).where(members.c.id==mid).values(password_hash=hashed));g.db.execute(delete(sessions).where(sessions.c.member_id==mid));remember_issued_password(mid,plain,hashed)
   account_audit(mid,'password_bulk_issue',{'batchId':batch,'replaceExisting':replace,'passwordMode':password_mode});updated.append(mid)
  return jsonify(ok=True,updated=len(updated),skipped=len(skipped),updatedIds=updated)
 @app.post('/api/student-accounts/export')
 def export_student_accounts():
  p=body();allowed=manageable_student_ids();ids=p.get('ids');include=p.get('includePasswords') is True
  if not isinstance(ids,list) or not ids or len(ids)>3000 or any(not isinstance(mid,str) for mid in ids) or len(set(ids))!=len(ids):fail('Chọn từ 1–3000 học sinh, không trùng.')
  if any(mid not in allowed for mid in ids):fail('Có học sinh ngoài phạm vi quản lý. Chưa xuất tài khoản.',403)
  from openpyxl import Workbook
  pupils={row['id']:row for row in rows(members)};all_courses=rows(courses);es=rows(enrollments);vault={row['member_id']:row for row in rows(student_credentials)};owned={c['id']:c for c in all_courses if may_teach(g.member,c)};labels_by_student={}
  for e in es:
   if e['course_id'] in owned:
    c=owned[e['course_id']];labels_by_student.setdefault(e['member_id'],[]).append(c['name']+' · '+c['subject'])
  audits=[];book=Workbook();sheet=book.active;sheet.title='Tai khoan hoc sinh';sheet.freeze_panes='A2'
  headers=['Họ và tên','SBD / Tên đăng nhập','Lớp / môn']+(['Mật khẩu đã cấp','Ghi chú mật khẩu'] if include else [])
  sheet.append(headers)
  for mid in ids:
   pupil=pupils[mid];labels='; '.join(labels_by_student.get(mid,[]));values=[pupil['name'],pupil['username'],labels]
   if include:
    record=vault.get(mid);plain=open_password(app.config['SECRET_KEY'],mid,record['encrypted_password'],pupil['password_hash']) if record else None;values += [plain or '', 'Mật khẩu do nhà trường cấp' if plain is not None else 'Không đọc lại được; cần đặt mật khẩu mới']
   row=sheet.max_row+1
   for column,value in enumerate(values,1):
    cell=sheet.cell(row,column,str(value));cell.data_type='s';cell.number_format='@'
   audits.append(dict(id=uid(),actor_id=g.member['id'],student_id=mid,action='password_export' if include else 'account_export',details='{}',created_at=now()))
  g.db.execute(insert(account_audits),audits)
  for column,width in [('A',32),('B',25),('C',42),('D',28),('E',52)]:sheet.column_dimensions[column].width=width
  sheet.auto_filter.ref=sheet.dimensions;out=io.BytesIO();book.save(out);out.seek(0)
  return send_file(out,mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',as_attachment=True,download_name='tai-khoan-hoc-sinh.xlsx',max_age=0)
 @app.post('/api/student-roster/preview')
 def preview_roster():
  require_member()
  if g.member['role'] not in ['admin','teacher']:fail('Chỉ giáo viên và quản trị viên.',403)
  if request.form.get('newClass')!='true':teach(text(request.form.get('courseId')))
  students,errors=parse_roster(request.files.get('file'))
  return jsonify(students=students,errors=errors)
 @app.get('/api/student-roster/template')
 def roster_template():
  require_member()
  if g.member['role'] not in ['admin','teacher']:fail('Chỉ giáo viên và quản trị viên.',403)
  from openpyxl import Workbook
  w=Workbook();sheet=w.active;sheet.title='Danh sach hoc sinh'
  sheet.append(['STT','Mã định danh Bộ GD&ĐT','Họ và tên'])
  sheet.append([1,'HS001','Nguyễn Văn A']);sheet.cell(2,2).number_format='@'
  sheet.column_dimensions['B'].width=30;sheet.column_dimensions['C'].width=35
  out=io.BytesIO();w.save(out);out.seek(0)
  return send_file(out,as_attachment=True,download_name='mau-danh-sach-hoc-sinh.xlsx')
 @app.post('/api/exams/<rid>/monitor')
 def exam_monitor(rid):
  require_member()
  if g.member['role']!='student':fail('Chỉ học sinh mới ghi nhận giám sát.',403)
  p=body();r=one(records,and_(records.c.id==rid,records.c.kind=='assignment'))
  if not r:fail('Không tìm thấy đề.',404)
  read(r['course_id']);g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
  previous=one(submissions,and_(submissions.c.assignment_id==rid,submissions.c.member_id==g.member['id']))
  attempt=(json.loads(previous['data']).get('attemptCount',1) if previous else 0)+1
  key=and_(attempt_exams.c.assignment_id==rid,attempt_exams.c.member_id==g.member['id'],attempt_exams.c.attempt==attempt)
  frozen=g.db.execute(select(attempt_exams).where(key).with_for_update()).mappings().first()
  if not frozen:fail('Chưa bắt đầu lượt làm bài.',409)
  data=json.loads(frozen['data']);monitor=data.setdefault('monitoring',{'fullscreenExits':0,'events':[],'autoSubmitted':False})
  if p.get('event')!='fullscreen_exit':fail('Sự kiện giám sát không hợp lệ.')
  monitor['fullscreenExits']=int(monitor.get('fullscreenExits',0))+1
  monitor.setdefault('events',[]).append({'number':monitor['fullscreenExits'],'at':now(),'type':'fullscreen_exit'})
  # Every fullscreen exit closes this attempt; the client submits the answers already entered.
  auto=True
  monitor['autoSubmitted']=True
  g.db.execute(update(attempt_exams).where(key).values(data=json.dumps(data,ensure_ascii=False)))
  return jsonify(count=monitor['fullscreenExits'],autoSubmit=auto,events=monitor['events'])
 @app.post('/api/exams/<rid>/clock')
 def exam_clock(rid):
  require_member()
  if g.member['role']!='student':fail('Chỉ học sinh được bắt đầu làm bài.',403)
  r=one(records,and_(records.c.id==rid,records.c.kind=='assignment'))
  if not r:fail('Không tìm thấy bài tập.',404)
  read(r['course_id'])
  g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
  r=g.db.execute(select(records).where(records.c.id==rid).with_for_update()).mappings().first()
  if not r:fail('Không tìm thấy bài tập.',404)
  read(r['course_id']);d=assigned_exam(json.loads(r['data']),rid,g.member['id'])
  if d.get('bankOnly') or not matches_grade(d,get_course(r['course_id'])):fail('Đề chưa được giao cho lớp của bạn.',403)
  current=int(time.time())
  if d.get('closedAt'):fail('Đề đã đóng.',409)
  if d.get('opensAt') and current<parse_date(d['opensAt']):fail('Chưa đến giờ làm bài.',409)
  previous=one(submissions,and_(submissions.c.assignment_id==rid,submissions.c.member_id==g.member['id']))
  completed=json.loads(previous['data']).get('attemptCount',1) if previous else 0
  if d.get('maxAttempts',1)!=0 and completed>=d.get('maxAttempts',1):fail('Đã hết số lần làm bài.',409)
  attempt=completed+1
  key=and_(exam_clocks.c.assignment_id==rid,exam_clocks.c.member_id==g.member['id'],exam_clocks.c.attempt==attempt)
  clock=one(exam_clocks,key)
  frozen=one(attempt_exams,and_(attempt_exams.c.assignment_id==rid,attempt_exams.c.member_id==g.member['id'],attempt_exams.c.attempt==attempt))
  if frozen:d=json.loads(frozen['data'])
  else:
   seen=set()
   if previous:
    old=json.loads(previous['data'])
    for entry in [old]+old.get('history',[]):
     for q in (entry.get('examSnapshot') or {}).get('questions',[])+(entry.get('examSnapshot') or {}).get('essays',[]):
      seen.add(str(q.get('sourceBankId') or q.get('bankId') or q.get('id') or ''))
   bank=[row for row in rows(records) if row['kind']=='questionBank'] if attempt>1 else []
   d=retake_exam(d,bank,seen) if attempt>1 else d
   g.db.execute(insert(attempt_exams).values(assignment_id=rid,member_id=g.member['id'],attempt=attempt,data=json.dumps(d,ensure_ascii=False)))
  if not clock:
   if d.get('due') and current>parse_due(d['due']):fail('Đã hết hạn nộp.',409)
   started=current
   g.db.execute(insert(exam_clocks).values(assignment_id=rid,member_id=g.member['id'],attempt=attempt,started_at=started))
  else:started=clock['started_at']
  deadlines=[]
  if d.get('minutes'):deadlines.append(started+int(d['minutes'])*60)
  if d.get('due'):
   due_value=str(d['due']).strip()
   due_timestamp=parse_date(due_value)
   # Date-only deadlines mean the end of that calendar day, not midnight at its start.
   if re.fullmatch(r'\\d{4}-\\d{2}-\\d{2}',due_value):due_timestamp+=86400-1
   deadlines.append(int(due_timestamp))
  return jsonify(startedAt=started*1000,deadline=min(deadlines)*1000 if deadlines else None,serverNow=current*1000,attempt=attempt,exam={**{k:v for k,v in d.items() if k not in ('variants','answerGuide','answerNotes','resources','_reminderSent')},'monitoring':d.get('monitoring',{}),'questions':[{k:v for k,v in q.items() if k not in ('correct','outcome')} for q in d.get('questions',[])],'essays':[{k:v for k,v in q.items() if k not in ('correct','outcome')} for q in d.get('essays',[])]})
 @app.post('/api/school')
 @app.post('/api/exams')
 @app.post('/api/submissions')
 def action():
  if request.path in ['/api/exams','/api/submissions']:
   try:p=json.loads(request.form.get('payload','{}'))
   except Exception:fail('Dữ liệu đề không hợp lệ.')
   if not isinstance(p,dict):fail('Dữ liệu chưa hợp lệ.')
   if request.path=='/api/exams' and (p.get('action')!='record' or p.get('kind')!='assignment'):fail('Yêu cầu tạo đề chưa hợp lệ.')
   if request.path=='/api/submissions' and p.get('action')!='submit':fail('Yêu cầu nộp bài chưa hợp lệ.')
  else:p=body()
  a=p.get('action');m=g.member
  if a in ['approveTeacherRegistration','rejectTeacherRegistration']:
   admin()
   if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246853)'))
   rid=text(p.get('id'));r=g.db.execute(select(teacher_registrations).where(teacher_registrations.c.id==rid).with_for_update()).mappings().first()
   if not r or r['status']!='pending':fail('Đăng ký đã được xử lý hoặc không tồn tại.',409)
   mid=None
   if a=='approveTeacherRegistration':
    if one(members,members.c.username==r['username']):fail('Tên đăng nhập đã được sử dụng. Chưa duyệt tài khoản.',409)
    mid=uid();g.db.execute(insert(members).values(id=mid,username=r['username'],name=r['name'],email=r['email'] or None,password_hash=r['password_hash'],role='teacher',disabled=0))
   g.db.execute(update(teacher_registrations).where(teacher_registrations.c.id==rid).values(status='approved' if mid else 'rejected',reviewed_at=now(),reviewed_by=m['id'],member_id=mid,password_hash=''))
  elif a=='requestClass':
   if m['role']!='teacher':fail('Chỉ giáo viên được gửi yêu cầu tạo lớp.',403)
   if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246855)'))
   data={'name':text(p.get('name')),'subject':' '.join(text(p.get('subject')).split()),'grade':str(p.get('grade') or '')}
   if data['grade'] not in [str(i) for i in range(1,13)]:fail('Chọn khối lớp từ 1–12.')
   data['students']=roster_students(p['students']) if p.get('students') else []
   if any(c['teacher_id']==m['id'] and normalized(c['name'])==normalized(data['name']) and normalized(c['subject'])==normalized(data['subject']) for c in rows(courses)):fail('Lớp / môn này đã được tạo. Tải danh sách học sinh vào lớp hiện có.',409)
   if any(r['author_id']==m['id'] and r['status']=='pending' and normalized(json.loads(r['data'])['name'])==normalized(data['name']) and normalized(json.loads(r['data'])['subject'])==normalized(data['subject']) for r in rows(class_requests)):fail('Lớp / môn này đang chờ quản trị duyệt.',409)
   g.db.execute(insert(class_requests).values(id=uid(),author_id=m['id'],data=json.dumps(data,ensure_ascii=False),status='pending',created_at=now()))
  elif a in ['approveClass','rejectClass']:
   admin()
   if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246855)'))
   rid=text(p.get('id'));r=g.db.execute(select(class_requests).where(class_requests.c.id==rid).with_for_update()).mappings().first()
   if not r or r['status']!='pending':fail('Yêu cầu tạo lớp đã được xử lý hoặc không tồn tại.',409)
   data=json.loads(r['data']);cid=None;credentials=[]
   if a=='approveClass':
    teacher=one(members,and_(members.c.id==r['author_id'],members.c.role=='teacher',members.c.disabled==0))
    if not teacher:fail('Giáo viên không còn hoạt động. Không thể duyệt lớp.',409)
    if any(c['teacher_id']==r['author_id'] and normalized(c['name'])==normalized(data['name']) and normalized(c['subject'])==normalized(data['subject']) for c in rows(courses)):fail('Lớp / môn này đã tồn tại. Hãy từ chối yêu cầu trùng.',409)
    cid=uid();g.db.execute(insert(courses).values(id=cid,name=data['name'],subject=data['subject'],teacher_id=r['author_id']))
    g.db.execute(insert(records).values(id='course-config:'+cid,course_id=cid,kind='courseConfig',author_id=m['id'],data=json.dumps({'grade':data['grade']}),created_at=now()))
    if data.get('students'):
     credentials=import_roster(cid,data['students'])
     g.db.execute(insert(rosters).values(id=uid(),course_id=cid,author_id=r['author_id'],data=json.dumps(data['students'],ensure_ascii=False),status='approved',created_at=now()))
   g.db.execute(update(class_requests).where(class_requests.c.id==rid).values(status='approved' if cid else 'rejected',reviewed_at=now(),reviewed_by=m['id'],course_id=cid))
   return jsonify(ok=True,courseId=cid)
  elif a=='submitRoster':
   cid=text(p.get('courseId'));teach(cid);students=roster_students(p.get('students'))
   g.db.execute(select(courses).where(courses.c.id==cid).with_for_update()).first()
   credentials=import_roster(cid,students)
   g.db.execute(insert(rosters).values(id=uid(),course_id=cid,author_id=m['id'],data=json.dumps(students,ensure_ascii=False),status='approved',created_at=now()))
   return jsonify(ok=True,credentials=credentials)
  elif a in ['approveRoster','rejectRoster']:
   admin();rid=text(p.get('id'));r=one(rosters,rosters.c.id==rid)
   if not r or r['status']!='pending':fail('Danh sách đã được xử lý hoặc không tồn tại.',409)
   get_course(r['course_id']);g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
   r=g.db.execute(select(rosters).where(rosters.c.id==rid).with_for_update()).mappings().first()
   if not r or r['status']!='pending':fail('Danh sách đã được xử lý hoặc không tồn tại.',409)
   credentials=[]
   if a=='approveRoster':
    credentials=import_roster(r['course_id'],json.loads(r['data']))
   g.db.execute(update(rosters).where(rosters.c.id==rid).values(status='approved' if a=='approveRoster' else 'rejected'))
   return jsonify(ok=True,credentials=credentials)
  elif a=='member':
   admin();role=p.get('role')
   if role not in ['teacher','student']:fail('Vai trò chưa hợp lệ.')
   mid=uid();hashed=password(p.get('password'));g.db.execute(insert(members).values(id=mid,username=username(p.get('username')),password_hash=hashed,name=text(p.get('name')),email=text(p.get('email',''),200,False),role=role,disabled=0))
   if role=='student':remember_issued_password(mid,p['password'],hashed)
  elif a=='toggleMember':
   admin();x=one(members,members.c.id==text(p.get('id')))
   if not x or x['role']=='admin':fail('Không thể khóa quản trị viên.')
   g.db.execute(update(members).where(members.c.id==x['id']).values(disabled=0 if x['disabled'] else 1));g.db.execute(delete(sessions).where(sessions.c.member_id==x['id']))
  elif a in ['password','resetPassword']:
   if a=='resetPassword':
    target=text(p.get('id'));x=one(members,members.c.id==target)
    if x and x['role']=='student':managed_student(target)
    else:admin()
    if not x or x['role']=='admin':fail('Hãy dùng mục đổi mật khẩu của tôi cho quản trị viên.')
   else:
    target=m['id']
    if not isinstance(p.get('oldPassword'),str) or not check_password_hash(m['password_hash'],p['oldPassword']):fail('Mật khẩu hiện tại chưa đúng.')
   hashed=password(p.get('password'));g.db.execute(update(members).where(members.c.id==target).values(password_hash=hashed));g.db.execute(delete(sessions).where(sessions.c.member_id==target))
   if a=='resetPassword' and x['role']=='student':remember_issued_password(target,p['password'],hashed);account_audit(target,'password_reset')
   elif a=='password' and m['role']=='student':g.db.execute(delete(student_credentials).where(student_credentials.c.member_id==target))
  elif a=='course':
   admin();tid=text(p.get('teacherId'));t=one(members,and_(members.c.id==tid,members.c.role=='teacher',members.c.disabled==0))
   if not t:fail('Chọn giáo viên đang hoạt động.')
   values={'name':text(p.get('name')),'subject':text(p.get('subject')),'teacher_id':tid}
   cid=p.get('id') or uid()
   if p.get('id'):get_course(cid);g.db.execute(update(courses).where(courses.c.id==cid).values(**values))
   else:g.db.execute(insert(courses).values(id=cid,**values))
   grade=str(p.get('grade') or '')
   if grade and grade not in [str(i) for i in range(1,13)]:fail('Khối lớp từ 1–12.')
   if 'grade' in p:
    config_id='course-config:'+cid;value=json.dumps({'grade':grade})
    if one(records,records.c.id==config_id):g.db.execute(update(records).where(records.c.id==config_id).values(data=value))
    else:g.db.execute(insert(records).values(id=config_id,course_id=cid,kind='courseConfig',author_id=m['id'],data=value,created_at=now()))
  elif a=='enroll':
   admin();cid=text(p.get('courseId'));get_course(cid);mid=text(p.get('memberId'));x=one(members,and_(members.c.id==mid,members.c.role=='student',members.c.disabled==0))
   if not x:fail('Chọn học sinh đang hoạt động.')
   g.db.execute(select(courses).where(courses.c.id==cid).with_for_update()).first()
   where=and_(enrollments.c.course_id==cid,enrollments.c.member_id==mid)
   if p.get('remove'):remove_roster_student(cid,mid)
   else:
    if not one(enrollments,where):g.db.execute(insert(enrollments).values(course_id=cid,member_id=mid))
    reactivate_removed_student(cid,mid)
  elif a=='archiveBankExam':
   r=one(records,records.c.id==text(p.get('id')))
   if not r:fail('Không tìm thấy đề.',404)
   r=own_source(r);d=json.loads(r['data']);d['bankArchivedAt']=now();g.db.execute(update(records).where(records.c.id==r['id']).values(data=json.dumps(d,ensure_ascii=False)))
  elif a=='assignBankExam':
   staff_course(text(p.get('courseId')))
   if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246850)'))
   g.db.execute(select(courses).where(courses.c.id==p['courseId']).with_for_update()).first();root=one(records,records.c.id==text(p.get('id')))
   if not root or root['kind'] not in ['assignment','library']:fail('Không tìm thấy đề trong ngân hàng.',404)
   root=source_record(root);g.db.execute(select(records).where(records.c.id==root['id']).with_for_update()).first();root=one(records,records.c.id==root['id']);d=json.loads(root['data'])
   if d.get('bankArchivedAt'):fail('Đề đã xóa khỏi ngân hàng.',409)
   if root['kind']=='library' and d.get('category')!='exam':fail('Tài liệu không thuộc ngân hàng đề.')
   cid=text(p['courseId']);c=get_course(cid)
   if not matches_grade(d,c):fail('Khối đề không khớp khối lớp nhận bài.')
   rid=uid();data=copy_exam_data(d,rid)
   if root['kind']=='library':
    file=one(library_files,library_files.c.record_id==root['id'])
    data.update(type='essay',questions=[],essays=[])
    if file:data['file']={'name':file['name'],'mime':file['mime'],'size':file['size'],'url':'/api/exams/'+rid+'/file','preview':{'kind':'pdf'} if file['mime']=='application/pdf' else None}
   for field in ['closedAt','closedBy','bankArchivedAt','bankOnly','category']:data.pop(field,None)
   data.update(bankSourceId=root['id'],sourceAuthorId=root['author_id'],createdAt=now(),updatedAt=now(),assignedAt=now(),assignedBy=m['id'],maxAttempts=p.get('maxAttempts',1),opensAt=p.get('opensAt',''),due=p.get('due',''),gradingMode=p.get('gradingMode','auto'),subject=c['subject'])
   try:data['reminder']=normalize_reminder(p.get('reminder',data.get('reminder')),data.get('opensAt'),data.get('due'))
   except ValueError as error:fail(str(error))
   for key,label in [('allowDownload','Quyền tải đề'),('allowViewScore','Quyền xem điểm'),('allowViewAnswers','Quyền xem đáp án')]:
    if key in p:
     if type(p[key]) is not bool:fail(label+' chưa hợp lệ.')
     data[key]=p[key]
   if 'minimumScore' in p:
    value=p['minimumScore']
    if type(value) not in [int,float] or not math.isfinite(value) or not 0<=value<=float(data.get('gradingScale',10)):fail('Điểm tối thiểu phải nằm trong thang điểm của đề.')
    if value>0 and (data.get('type')!='quiz' or data.get('gradingMode','auto')!='auto'):fail('Chỉ bật điểm tối thiểu với đề trắc nghiệm tự động chấm.')
    data['minimumScore']=round(float(value),2)
   configure_code_policy(data,p.get('codePolicy',data.get('codePolicy','random')),p.get('fixedExamCode',data.get('fixedExamCode','')))
   if data['gradingMode'] not in ['auto','semi','manual'] or type(data['maxAttempts']) is not int or not 0<=data['maxAttempts']<=100:fail('Cách chấm hoặc số lượt không hợp lệ.')
   for field in ['opensAt','due']:
    if data[field]:parse_date(data[field])
   if data['opensAt'] and data['due'] and parse_date(data['opensAt'])>=parse_date(data['due']):fail('Hạn nộp phải sau giờ mở.')
   g.db.execute(insert(records).values(id=rid,course_id=cid,kind='assignment',author_id=m['id'],data=json.dumps(data,ensure_ascii=False),created_at=now()))
  elif a=='attendanceBatch':
   cid=text(p.get('courseId'));teach(cid);g.db.execute(select(courses).where(courses.c.id==cid).with_for_update()).first()
   day=text(p.get('date'));session=p.get('session');entries=p.get('entries')
   try:
    if datetime.strptime(day,'%Y-%m-%d').strftime('%Y-%m-%d')!=day:raise ValueError()
   except ValueError:fail('Ngày điểm danh chưa hợp lệ.')
   if session not in ['Sáng','Chiều','Tối'] or not isinstance(entries,list):fail('Buổi hoặc danh sách chưa hợp lệ.')
   enrolled_ids={row['member_id'] for row in rows(enrollments) if row['course_id']==cid}
   if not entries or any(not isinstance(row,dict) for row in entries) or len(entries)!=len(enrolled_ids) or {row.get('memberId') for row in entries}!=enrolled_ids:fail('Danh sách lớp đã thay đổi. Tải lại trước khi điểm danh.',409)
   if any(row.get('status') not in ['Có mặt','Vắng có phép','Vắng không phép','Đi muộn','Học bù'] for row in entries):fail('Chọn trạng thái cho đủ học sinh.')
   existing=[r for r in rows(records) if r['kind']=='attendance' and r['course_id']==cid and json.loads(r['data']).get('date')==day and json.loads(r['data']).get('session','Sáng')==session and json.loads(r['data']).get('memberId') in enrolled_ids]
   versions=sorted([{'id':r['id'],'updatedAt':json.loads(r['data']).get('updatedAt','')} for r in existing],key=lambda r:r['id'])
   expected=p.get('expected',[])
   if not isinstance(expected,list) or expected!=versions:fail('Điểm danh đã thay đổi ở phiên khác. Tải lại ngày / buổi rồi điểm danh lại.',409)
   if existing and p.get('replace') is not True:fail('Buổi này đã lưu. Hãy chọn Điểm danh lại.',409)
   stamp=now()+':'+uid()
   for entry in entries:
    d={'memberId':entry['memberId'],'date':day,'session':session,'status':entry['status'],'updatedAt':stamp}
    matches=[r for r in existing if json.loads(r['data']).get('memberId')==entry['memberId']]
    if matches:
     g.db.execute(update(records).where(records.c.id==matches[0]['id']).values(data=json.dumps(d,ensure_ascii=False)))
     for duplicate in matches[1:]:g.db.execute(delete(records).where(records.c.id==duplicate['id']))
    else:g.db.execute(insert(records).values(id=uid(),course_id=cid,kind='attendance',author_id=m['id'],data=json.dumps(d,ensure_ascii=False),created_at=now()))
  elif a=='assignmentSettings':
   r=one(records,and_(records.c.id==text(p.get('id')),records.c.kind=='assignment'))
   if not r:fail('Không tìm thấy đề.',404)
   if 'answerGuide' in p:
    r=own_source(r)
    if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246850)'))
   assess(r);g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
   r=g.db.execute(select(records).where(records.c.id==r['id']).with_for_update()).mappings().first();d=json.loads(r['data'])
   for key in ['allowViewScore','allowViewAnswers','allowDownload']:
    if key in p:
     if type(p[key]) is not bool:fail('Cấu hình công bố chưa hợp lệ.')
     d[key]=p[key]
   if 'minimumScore' in p:
    value=p['minimumScore']
    if type(value) not in [int,float] or not math.isfinite(value) or not 0<=value<=float(d.get('gradingScale',10)):fail('Điểm tối thiểu phải nằm trong thang điểm của đề.')
    if value>0 and (d.get('type')!='quiz' or d.get('gradingMode','auto')!='auto'):fail('Chỉ bật điểm tối thiểu với đề trắc nghiệm tự động chấm.')
    d['minimumScore']=round(float(value),2)
   if 'reminder' in p:
    try:d['reminder']=normalize_reminder(p['reminder'],d.get('opensAt'),d.get('due'))
    except ValueError as error:fail(str(error))
   if 'answerGuide' in p:d['answerGuide']=text(p['answerGuide'],30000,False);d['updatedAt']=now()
   if 'codePolicy' in p:
    policy=p['codePolicy'];fixed=p.get('fixedExamCode','')
    changed=policy!=d.get('codePolicy','random') or (policy=='fixed' and fixed!=d.get('fixedExamCode'))
    if changed and (one(submissions,submissions.c.assignment_id==r['id']) or one(exam_clocks,exam_clocks.c.assignment_id==r['id'])):fail('Đã có học sinh bắt đầu làm hoặc nộp bài. Không thể đổi cách phân mã đề.',409)
    configure_code_policy(d,policy,fixed);d['updatedAt']=now()
   g.db.execute(update(records).where(records.c.id==r['id']).values(data=json.dumps(d,ensure_ascii=False)))
   if 'answerGuide' in p:propagate_source_metadata(r['id'],{'answerGuide':d['answerGuide'],'updatedAt':d['updatedAt']})
  elif a=='record':
   cid=text(p.get('courseId'));kind=p.get('kind');d=p.get('data')
   if kind not in ['assignment','lesson','schedule','attendance','grade','message'] or not isinstance(d,dict):fail('Dữ liệu chưa hợp lệ.')
   if kind=='message' and m['role']=='student':read(cid);d['memberId']=m['id'];d['read']=False
   elif kind=='assignment':staff_course(cid)
   else:teach(cid)
   if kind in ['assignment','lesson','schedule','grade','message']:d['title']=text(d.get('title'))
   if kind in ['lesson','assignment','message']:d['body']=text(d.get('body'),20000 if kind!='message' else 4000)
   if d.get('url') and not re.match(r'^https?://',str(d['url']),re.I):fail('Liên kết không hợp lệ.')
   if kind=='assignment':
    validate_exam_data(d);configure_code_policy(d,d.get('codePolicy','random'),d.get('fixedExamCode',''));d['subject']=get_course(cid)['subject'];stamp=now();d['createdAt']=stamp;d['updatedAt']=stamp
    if not d.get('bankOnly') and not matches_grade(d,get_course(cid)):fail('Khối đề không khớp hoặc lớp chưa ghi khối. Chọn khối cho lớp trước khi giao.')
    if d.get('gradingMode','auto') not in ['auto','semi','manual']:fail('Cách chấm không hợp lệ.')
    d.pop('bankSourceId',None);d.pop('bankArchivedAt',None)
    for key in ['closedAt','closedBy','resources','answerGuide']:d.pop(key,None)
    for key,default in [('allowViewScore',True),('allowViewAnswers',False),('allowDownload',True)]:
     if type(d.get(key,default)) is not bool:fail('Cấu hình công bố chưa hợp lệ.')
   if kind=='schedule':parse_date(d.get('at'));d['room']=text(d.get('room'))
   if kind in ['grade','attendance'] or (kind=='message' and m['role']!='student' and d.get('memberId')!='all'):
    mid=text(d.get('memberId'))
    if not one(enrollments,and_(enrollments.c.course_id==cid,enrollments.c.member_id==mid)):fail('Học sinh không thuộc lớp / môn này.')
   if kind=='grade':
    if type(d.get('score')) not in [int,float] or not math.isfinite(d['score']) or not 0<=d['score']<=10:fail('Điểm từ 0 đến 10.')
    if d.get('date'):
     try:
      if datetime.strptime(d['date'],'%Y-%m-%d').strftime('%Y-%m-%d')!=d['date']:raise ValueError()
     except (ValueError,TypeError):fail('Ngày nhập điểm chưa hợp lệ.')
   if kind=='attendance':
    g.db.execute(select(courses).where(courses.c.id==cid).with_for_update()).first()
    d['updatedAt']=now()+':'+uid()
    d['session']=d.get('session','Sáng')
    if d['session'] not in ['Sáng','Chiều','Tối']:fail('Buổi chưa hợp lệ.')
    try:
     if datetime.strptime(d.get('date',''),'%Y-%m-%d').strftime('%Y-%m-%d')!=d.get('date'):raise ValueError()
    except (ValueError,TypeError):fail('Ngày điểm danh chưa hợp lệ.')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(d.get('date'))) or d.get('status') not in ['Có mặt','Vắng có phép','Vắng không phép','Đi muộn','Học bù']:fail('Điểm danh chưa hợp lệ.')
    prev=next((r for r in rows(records) if r['course_id']==cid and r['kind']=='attendance' and json.loads(r['data']).get('memberId')==d['memberId'] and json.loads(r['data']).get('date')==d['date'] and json.loads(r['data']).get('session','Sáng')==d['session']),None)
    if prev:g.db.execute(update(records).where(records.c.id==prev['id']).values(data=json.dumps(d,ensure_ascii=False)));return jsonify(ok=True)
   if kind=='message':d['read']=False
   rid=uid();file_data=None;r2_file_rows=[]
   if request.path=='/api/exams':
    file=request.files.get('file')
    if file and file.filename and not(d.get('source')=='uploaded' and d.get('variants')):
     uploaded=exam_upload(file)
     if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246831)'))
     storage_provider=use_exam_object_storage(uploaded);used=stored_file_bytes()
     if not storage_provider and used+uploaded['size']>250*1024*1024:fail('Kho tệp cũ trong database đã đạt 250 MB. Hãy kết nối Google Drive để lưu PDF bên ngoài.')
     if storage_provider:r2_file_rows.append(save_exam_object(rid,'main',uploaded))
     else:file_data=dict(id=uid(),record_id=rid,**{k:uploaded[k] for k in ['name','mime','size','content']})
     d['file']={'name':uploaded['name'],'mime':uploaded['mime'],'size':uploaded['size'],'url':'/api/exams/'+rid+'/file','preview':uploaded['preview']}
   variant_uploads=[]
   if request.path=='/api/exams' and d.get('source')=='uploaded' and d.get('variants'):
    for v in d['variants']:
     uploaded=exam_upload(request.files.get('file_'+v['code']))
     if use_exam_object_storage(uploaded):r2_file_rows.append(save_exam_object(rid,'variant:'+v['code'],uploaded))
     else:variant_uploads.append(dict(id=uid(),record_id=rid,code=v['code'],**{k:uploaded[k] for k in ['name','mime','size','content']}))
     v['file']={k:uploaded[k] for k in ['name','mime','size','preview']};v['file']['url']='/api/exams/'+rid+'/files/'+v['code']
    if sum(f['size'] for f in variant_uploads)+sum(x['size'] for x in r2_file_rows if x['slot'].startswith('variant:'))>25*1024*1024:fail('Tổng tệp mã đề tối đa 25 MB.')
    if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246831)'))
    if stored_file_bytes()+sum(f['size'] for f in variant_uploads)>250*1024*1024:fail('Kho tệp cũ trong database đã đạt 250 MB.')
    d['file']=d['variants'][0]['file']
   if kind=='assignment':sync_exam_questions_to_bank(cid,m['id'],rid,d.get('title',''),d,bool(d.get('questionBankVersion')))
   g.db.execute(insert(records).values(id=rid,course_id=cid,kind=kind,author_id=m['id'],data=json.dumps(d,ensure_ascii=False),created_at=now()))
   for values in variant_uploads:g.db.execute(insert(exam_files).values(**values))
   if file_data:g.db.execute(insert(library_files).values(**file_data))
   for values in r2_file_rows:g.db.execute(insert(exam_object_files).values(**values))
  elif a=='submit':
   if m['role']!='student':fail('Chỉ học sinh được nộp bài.',403)
   r=one(records,and_(records.c.id==text(p.get('assignmentId')),records.c.kind=='assignment'))
   if not r:fail('Không tìm thấy bài tập.',404)
   read(r['course_id']);g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
   r=g.db.execute(select(records).where(records.c.id==r['id']).with_for_update()).mappings().first()
   read(r['course_id']);d=assigned_exam(json.loads(r['data']),r['id'],m['id'])
   if d.get('bankOnly'):fail('Đề chưa được giao cho lớp.',403)
   if not matches_grade(d,get_course(r['course_id'])):fail('Đề không thuộc khối lớp của bạn.',403)
   if p.get('examCode') is not None and p['examCode']!=d.get('examCode',''):fail('Mã đề đã thay đổi. Mở lại đề trước khi làm bài.',409)
   if d.get('closedAt'):fail('Đề đã đóng, không nhận thêm bài nộp.',409)
   if d.get('opensAt') and time.time()<parse_date(d['opensAt']):fail('Chưa đến giờ làm bài.')
   previous=g.db.execute(select(submissions).where(and_(submissions.c.assignment_id==r['id'],submissions.c.member_id==m['id'])).with_for_update()).mappings().first()
   prev=json.loads(previous['data']) if previous else None
   if previous and d.get('maxAttempts',1)!=0 and prev.get('attemptCount',1)>=d.get('maxAttempts',1):fail('Đã hết số lần làm bài.',409)
   attempt_number=(prev.get('attemptCount',1) if prev else 0)+1
   clock=one(exam_clocks,and_(exam_clocks.c.assignment_id==r['id'],exam_clocks.c.member_id==m['id'],exam_clocks.c.attempt==attempt_number))
   frozen=one(attempt_exams,and_(attempt_exams.c.assignment_id==r['id'],attempt_exams.c.member_id==m['id'],attempt_exams.c.attempt==attempt_number))
   if frozen:d=json.loads(frozen['data'])
   current_time=time.time()
   deadlines=[]
   if clock and d.get('minutes'):deadlines.append(clock['started_at']+int(d['minutes'])*60)
   if d.get('due'):deadlines.append(parse_due(d['due']))
   effective_deadline=min(deadlines) if deadlines else None
   timed_out=bool(clock and effective_deadline is not None and current_time>=effective_deadline)
   if d.get('due') and current_time>parse_due(d['due']) and not timed_out:fail('Đã hết hạn nộp.')
   uploads=request.files.getlist('files') if request.path=='/api/submissions' else []
   if len(uploads)>5:fail('Tối đa 5 file cho một lần nộp.')
   if uploads and d['type']=='quiz':fail('Đề trắc nghiệm không nhận file tự luận.')
   try:uploads=[read_attachment(file) for file in uploads]
   except ValueError as error:fail(str(error))
   if uploads:
    if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246831)'))
    if stored_file_bytes()+sum(file['size'] for file in uploads)>250*1024*1024:fail('Kho tệp đã đạt 250 MB.')
   if d.get('randomRetake') and attempt_number>1 and not frozen:fail('Hãy mở lại đề để bắt đầu lượt thi mới.',409)
   monitor_state=d.get('monitoring',{})
   auto_submitted=bool(monitor_state.get('autoSubmitted'))
   if p.get('autoSubmitted') and not auto_submitted:fail('Lệnh tự nộp không được hệ thống giám sát xác nhận.',403)
   essay_text=text(p.get('text',''),30000,False)
   if d['type']!='quiz' and not essay_text and not uploads and not (p.get('autoSubmitted') or timed_out):fail('Cần nhập bài tự luận hoặc đính kèm bài làm.')
   if d['type'] in ['quiz','mixed']:
    ans=p.get('answers');qs=d['questions']
    if not isinstance(ans,list) or len(ans)!=len(qs):fail('Cần trả lời đầy đủ các câu hỏi.')
    earned=sum(auto_question_score(q,ans[i],d.get('tfScoring','progressive'),bool(d.get('composed'))) for i,q in enumerate(qs))
    score=round(earned if d.get('composed') else earned/len(qs)*10,2)
    data={'answers':ans,'score':score,'feedback':''}
    if d['type']=='mixed':data.update(text=essay_text,quizScore=data['score'],score=None)
   else:data={'text':essay_text,'score':None,'feedback':''}
   if d.get('gradingMode')=='semi' and d['type']=='quiz':data.update(quizScore=data['score'],score=None)
   if d.get('gradingMode')=='manual':data.update(score=None);data.pop('quizScore',None)
   if d.get('minimumScore',0)>0 and not auto_submitted and not timed_out and (data.get('score') is None or data['score']<d['minimumScore']):fail('Chưa đạt điểm tối thiểu '+str(d['minimumScore'])+'/'+str(d.get('gradingScale',10))+'. Hãy kiểm tra và làm lại trước khi nộp.')
   if d.get('examCode'):data['examCode']=d['examCode']
   data['attemptCount']=attempt_number
   data['autoSubmitted']=auto_submitted
   data['timeExpired']=timed_out
   data['monitoring']=monitor_state
   data['examSnapshot']=d
   submitted_at=datetime.fromtimestamp(time.time(),timezone.utc).isoformat();data['submittedAt']=submitted_at
   clock=one(exam_clocks,and_(exam_clocks.c.assignment_id==r['id'],exam_clocks.c.member_id==m['id'],exam_clocks.c.attempt==data['attemptCount']))
   attach_attempt_times(data,submitted_at,{data['attemptCount']:clock['started_at']} if clock else {})
   sid=previous['id'] if previous else uid();file_values=[];data['attachments']=[]
   for file in uploads:
    fid=uid();file_values.append(dict(id=fid,submission_id=sid,attempt_count=data['attemptCount'],**file))
    data['attachments'].append({**{k:file[k] for k in ['name','mime','size']},'url':'/api/submissions/'+sid+'/files/'+fid})
   if previous:
    history=prev.get('history',[])
    history.append({k:v for k,v in prev.items() if k not in ['history','attemptScores','bestAttempt','bestScore','bestAttemptCount','bestSubmittedAt']}|{'submittedAt':previous['created_at']})
    data['history']=history  # Preserve every previous attempt; never discard older grades
    data['attemptScores']=with_best_result(prev,previous['created_at'])['attemptScores']
    data['bestAttempt']=prev.get('bestAttempt')
    with_best_result(data,submitted_at)
    g.db.execute(update(submissions).where(submissions.c.id==previous['id']).values(data=json.dumps(data,ensure_ascii=False),created_at=submitted_at))
   else:
    with_best_result(data,submitted_at);g.db.execute(insert(submissions).values(id=sid,assignment_id=r['id'],member_id=m['id'],data=json.dumps(data,ensure_ascii=False),created_at=submitted_at))
   for file in file_values:g.db.execute(insert(submission_files).values(**file))
  elif a=='grade':
   sub=one(submissions,submissions.c.id==text(p.get('id')))
   if not sub:fail('Không tìm thấy bài nộp.',404)
   r=one(records,records.c.id==sub['assignment_id'])
   if not r:fail('Không tìm thấy đề của bài nộp.',404)
   if g.member['role']=='teacher' and not may_teach(g.member,get_course(r['course_id'])):
    source_id=json.loads(r['data']).get('bankSourceId')
    source=one(records,and_(records.c.id==source_id,records.c.kind=='assignment')) if source_id else None
    if not source or source['author_id']!=g.member['id']:fail('Bạn không được phân công lớp này hoặc không phải tác giả đề gốc.',403)
   elif g.member['role'] not in ['teacher','admin']:fail('Chỉ giáo viên được chấm bài.',403)
   score=p.get('score')
   exam_scale=float(json.loads(r['data']).get('gradingScale',10))
   if type(score) not in [int,float] or not math.isfinite(score) or not 0<=score<=exam_scale:fail('Điểm từ 0 đến '+str(exam_scale)+'.')
   g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
   if not one(enrollments,and_(enrollments.c.course_id==r['course_id'],enrollments.c.member_id==sub['member_id'])):fail('Học sinh đã được xóa khỏi lớp. Khôi phục trước khi chấm.',409)
   sub=g.db.execute(select(submissions).where(submissions.c.id==sub['id']).with_for_update()).mappings().first();d=json.loads(sub['data'])
   try:d=grade_attempt(d,sub['created_at'],p.get('attemptCount',d.get('attemptCount',1)),score,text(p.get('feedback',''),4000,False),now(),m['id'])
   except ValueError as error:fail(str(error))
   g.db.execute(update(submissions).where(submissions.c.id==sub['id']).values(data=json.dumps(d,ensure_ascii=False)))
  elif a=='closeAssignment':
   r=one(records,and_(records.c.id==text(p.get('id')),records.c.kind=='assignment'))
   if not r:fail('Không tìm thấy đề.',404)
   assess(r);g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
   r=g.db.execute(select(records).where(records.c.id==r['id']).with_for_update()).mappings().first();d=json.loads(r['data'])
   if not d.get('closedAt'):
    d.update(closedAt=now(),closedBy=m['id']);g.db.execute(update(records).where(records.c.id==r['id']).values(data=json.dumps(d,ensure_ascii=False)))
  elif a=='removeRosterStudent':remove_roster_student(text(p.get('courseId')),text(p.get('memberId')))
  elif a=='restoreRosterStudent':restore_roster_student(text(p.get('id')))
  elif a=='readMessage':
   r=one(records,and_(records.c.id==text(p.get('id')),records.c.kind=='message'))
   if not r:fail('Không tìm thấy trao đổi.')
   c=exam_read(r);d=json.loads(r['data'])
   if may_teach(m,c) and (r['author_id']!=m['id'] or d.get('parentReminder')):d['read']=True
   elif m['role']=='student' and not d.get('parentReminder') and d.get('memberId') in [m['id'],'all'] and r['author_id']!=m['id']:d['readBy']=list(set(d.get('readBy',[])+[m['id']]))
   else:fail('Bạn không phải người nhận.',403)
   g.db.execute(update(records).where(records.c.id==r['id']).values(data=json.dumps(d,ensure_ascii=False)))
  elif a=='deleteRecord':
   r=one(records,records.c.id==text(p.get('id')))
   if not r:fail('Không tìm thấy nội dung.')
   if r['kind']=='library':
    if m['role']!='admin' and (m['role']!='teacher' or r['author_id']!=m['id']):fail('Chỉ người đăng hoặc quản trị viên được xóa tài liệu.',403)
    g.db.execute(delete(library_files).where(library_files.c.record_id==r['id']))
   else:
    assess(r);g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
   g.db.execute(delete(library_files).where(library_files.c.record_id==r['id']))
   g.db.execute(delete(exam_files).where(exam_files.c.record_id==r['id']))
   object_rows=[dict(x) for x in g.db.execute(select(exam_object_files).where(exam_object_files.c.record_id==r['id'])).mappings()]
   for obj in object_rows:
    refs=g.db.execute(select(func.count()).select_from(exam_object_files).where(exam_object_files.c.storage_key==obj['storage_key'])).scalar_one()
    if refs<=1:
     schedule_external_delete(obj['storage_key'])
   g.db.execute(delete(exam_object_files).where(exam_object_files.c.record_id==r['id']))
   g.db.execute(delete(submission_files).where(submission_files.c.submission_id.in_(select(submissions.c.id).where(submissions.c.assignment_id==r['id']))))
   g.db.execute(delete(exam_resources).where(exam_resources.c.record_id==r['id']))
   g.db.execute(delete(submissions).where(submissions.c.assignment_id==r['id']));g.db.execute(delete(records).where(records.c.id==r['id']))
  else:fail('Thao tác chưa hợp lệ.')
  return jsonify(ok=True)
 @app.post('/api/library')
 def save_library():
  if g.member['role'] not in ['admin','teacher']:fail('Chỉ giáo viên và quản trị viên được đăng tài liệu.',403)
  f=request.form;rid=f.get('id') or uid();existing=one(records,records.c.id==rid)
  if existing and (existing['kind']!='library' or (g.member['role']!='admin' and existing['author_id']!=g.member['id'])):fail('Bạn không được sửa tài liệu này.',403)
  cid=text(f.get('courseId'));c=teach(cid);category=f.get('category');grade=f.get('grade','')
  if category not in ['lesson','exam'] or grade not in [str(i) for i in range(1,13)]+['other']:fail('Chọn loại tài liệu và khối lớp hợp lệ.')
  if f.get('subject') and normalized(f['subject'])!=normalized(c['subject']):fail('Môn tài liệu phải khớp lớp / môn đã chọn.')
  d={'title':text(f.get('title')), 'body':text(f.get('body',''),10000,False),'url':text(f.get('url',''),2000,False),'category':category,'grade':grade,'subject':c['subject'],'published':f.get('published')=='true','updatedAt':now()}
  if d['url'] and not re.match(r'^https?://',d['url'],re.I):fail('Liên kết cần bắt đầu bằng http:// hoặc https://.')
  if existing:d['file']=json.loads(existing['data']).get('file')
  file=request.files.get('file');file_data=None
  if file and file.filename:
   name=secure_filename(file.filename) or 'tai-lieu';ext=Path(name).suffix.lower();allowed={'.pdf':'application/pdf','.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document','.xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet','.txt':'text/plain','.md':'text/markdown','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg'}
   if ext not in allowed:fail('Hỗ trợ PDF, DOCX, XLSX, TXT, MD và ảnh PNG/JPG.')
   content=file.stream.read(5*1024*1024+1)
   if not content or len(content)>5*1024*1024:fail('Tệp cần có nội dung và không vượt quá 5 MB.')
   file_data={'id':uid(),'record_id':rid,'name':name,'mime':allowed[ext],'size':len(content),'content':content}
   if category=='exam' and ext=='.docx':
    file.stream.seek(0);converted=exam_upload(file);name=converted['name'];content=converted['content'];file_data.update(**{k:converted[k] for k in ['name','mime','size','content']})
   if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246831)'))
   used=stored_file_bytes();old_size=g.db.execute(select(library_files.c.size).where(library_files.c.record_id==rid)).scalar_one_or_none() or 0
   if used-old_size+len(content)>250*1024*1024:fail('Thư viện đã đạt hạn mức tệp 250 MB. Hãy xóa tệp cũ hoặc dùng liên kết.')
   d['file']={'name':name,'mime':file_data['mime'],'size':len(content),'url':'/api/library/'+rid+'/file'}
  elif f.get('removeFile')=='true':d['file']=None
  if not d['body'] and not d['url'] and not d.get('file'):fail('Cần nội dung, liên kết hoặc tệp tài liệu.')
  values={'course_id':cid,'data':json.dumps(d,ensure_ascii=False)}
  if existing:g.db.execute(update(records).where(records.c.id==rid).values(**values))
  else:g.db.execute(insert(records).values(id=rid,kind='library',author_id=g.member['id'],created_at=now(),**values))
  if file_data or f.get('removeFile')=='true':g.db.execute(delete(library_files).where(library_files.c.record_id==rid))
  if file_data:g.db.execute(insert(library_files).values(**file_data))
  if category=='exam':
   for row in rows(records):
    if row['kind']!='assignment':continue
    previous=json.loads(row['data'])
    if previous.get('bankSourceId')!=rid:continue
    if not matches_grade(d,get_course(row['course_id'])):fail('Khối mới không khớp lớp đã giao.',409)
    previous.update(title=d['title'],body=d['body'],grade=d['grade'],updatedAt=now())
    if d.get('file'):previous['file']={**d['file'],'url':'/api/exams/'+row['id']+'/file'}
    else:previous.pop('file',None)
    g.db.execute(update(records).where(records.c.id==row['id']).values(data=json.dumps(previous,ensure_ascii=False)))
  return jsonify(ok=True,id=rid)
 @app.get('/api/library/<rid>/file')
 def download_library(rid):
  require_member();r=one(records,and_(records.c.id==rid,records.c.kind=='library'))
  if not r:fail('Không tìm thấy tài liệu.',404)
  d=json.loads(r['data'])
  if g.member['role']=='student':
   if not d.get('published'):fail('Tài liệu chưa được xuất bản.',403)
   c=read(r['course_id'])
   if d.get('category')=='exam' and not matches_grade(d,c):fail('Đề khác khối lớp.',403)
  f=one(library_files,library_files.c.record_id==rid)
  if not f:fail('Không tìm thấy tệp.',404)
  return send_file(io.BytesIO(f['content']),mimetype=f['mime'],download_name=f['name'],as_attachment=True,max_age=0)
 @app.post('/api/exams/<rid>/update')
 def update_bank_exam(rid):
  require_member();r=one(records,and_(records.c.id==rid,records.c.kind=='assignment'))
  if not r:fail('Không tìm thấy đề.',404)
  r=own_source(r);rid=r['id']
  if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246850)'))
  course_ids=sorted({row['course_id'] for row in rows(records) if row['kind']=='assignment' and (row['id']==rid or json.loads(row['data']).get('bankSourceId')==rid)})
  for cid in course_ids:g.db.execute(select(courses).where(courses.c.id==cid).with_for_update()).first()
  g.db.execute(select(records).where(records.c.id==rid).with_for_update()).first();r=one(records,records.c.id==rid);old=json.loads(r['data'])
  if request.form.get('expectedUpdatedAt') and request.form['expectedUpdatedAt']!=(old.get('updatedAt') or r['created_at']):fail('Đề vừa được cập nhật ở phiên khác. Mở lại đề trước khi sửa.',409)
  try:data=json.loads(request.form.get('data','{}'))
  except ValueError:fail('Nội dung đề chưa hợp lệ.')
  if not isinstance(data,dict):fail('Nội dung đề chưa hợp lệ.')
  data['title']=text(data.get('title'));data['body']=text(data.get('body',''),20000,False)
  if 'answerGuide' in data:data['answerGuide']=text(data['answerGuide'],30000,False)
  validate_exam_data(data)
  sync_exam_questions_to_bank(r['course_id'],r['author_id'],rid,data.get('title',old.get('title','')),data,bool(data.get('questionBankVersion')))
  targets=[row for row in rows(records) if row['kind']=='assignment' and (row['id']==rid or json.loads(row['data']).get('bankSourceId')==rid)]
  ids={row['id'] for row in targets};subs=[sub for sub in rows(submissions) if sub['assignment_id'] in ids]
  try:check_update(old,data,bool(subs))
  except ValueError as error:fail(str(error),409)
  for row in targets:
   if not json.loads(row['data']).get('bankOnly') and not matches_grade(data,get_course(row['course_id'])):fail('Khối đề mới không khớp lớp đã giao.',409)
  # Keep old files when only questions/keys are edited; accept replacements per code.
  data['file']=old.get('file')
  for v in data.get('variants',[]):v['file']=next((x.get('file') for x in old.get('variants',[]) if x['code']==v['code']),None)
  changes={k:data[k] for k in ['title','body','grade','minutes','questions','essays','variants','tfScoring','composed','source','answerGuide'] if k in data}
  changes['updatedAt']=now();planned=[];new_targets={}
  for row in targets:
   previous=json.loads(row['data']);fresh={**previous,**changes};fresh=copy_exam_data(fresh,row['id']);new_targets[row['id']]=fresh
   for sub in [s for s in subs if s['assignment_id']==row['id']]:
    try:regraded=regrade_submission(json.loads(sub['data']),sub['created_at'],previous,fresh,score_updated)
    except ValueError as error:fail(str(error),409)
    planned.append((sub,regraded))
  uploads=[]
  for code in [v['code'] for v in data.get('variants',[])] or ['']:
   file=request.files.get('file_'+code if code else 'file')
   if file and file.filename:uploads.append((code,exam_upload(file)))
  if uploads:
   if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246831)'))
   replaced=0
   old_objects={}
   for code,_ in uploads:
    existing=one(exam_files,and_(exam_files.c.record_id==rid,exam_files.c.code==code)) if code else one(library_files,library_files.c.record_id==rid)
    replaced+=existing['size'] if existing else 0
    old_objects[code]=one(exam_object_files,and_(exam_object_files.c.record_id==rid,exam_object_files.c.slot==('variant:'+code if code else 'main')))
   db_upload_size=sum(file['size'] for _,file in uploads if file['size']<1024*1024)
   if stored_file_bytes()-replaced+db_upload_size>250*1024*1024:fail('Kho tệp đã đạt 250 MB.')
   if sum(file['size'] for _,file in uploads)>25*1024*1024:fail('Tổng tệp thay thế tối đa 25 MB.')
   for code,file in uploads:
    slot='variant:'+code if code else 'main'
    table=exam_files if code else library_files;where=and_(table.c.record_id==rid,table.c.code==code) if code else table.c.record_id==rid
    g.db.execute(delete(table).where(where))
    old_object=old_objects.get(code)
    provider=use_exam_object_storage(file)
    if provider:
     new_object=save_exam_object(rid,slot,file)
     g.db.execute(delete(exam_object_files).where(and_(exam_object_files.c.record_id==rid,exam_object_files.c.slot==slot)))
     g.db.execute(insert(exam_object_files).values(**new_object))
    else:
     if old_object:
      refs=g.db.execute(select(func.count()).select_from(exam_object_files).where(exam_object_files.c.storage_key==old_object['storage_key'])).scalar_one()
      g.db.execute(delete(exam_object_files).where(exam_object_files.c.id==old_object['id']))
      if refs<=1:schedule_external_delete(old_object['storage_key'])
     g.db.execute(insert(table).values(id=uid(),record_id=rid,**({'code':code} if code else {}),**{k:file[k] for k in ['name','mime','size','content']}))
    if provider and old_object:
     refs=g.db.execute(select(func.count()).select_from(exam_object_files).where(exam_object_files.c.storage_key==old_object['storage_key'])).scalar_one()
     if refs<=1:delete_external_exam_object(old_object['storage_key'])
    for target_id,fresh in new_targets.items():
     meta={k:file[k] for k in ['name','mime','size','preview']};meta['url']='/api/exams/'+target_id+('/files/'+code if code else '/file')
     if code:
      next(v for v in fresh['variants'] if v['code']==code)['file']=meta
      if fresh['variants'][0]['code']==code:fresh['file']=meta
     else:fresh['file']=meta
  for target_id,fresh in new_targets.items():g.db.execute(update(records).where(records.c.id==target_id).values(data=json.dumps(fresh,ensure_ascii=False)))
  for sub,regraded in planned:g.db.execute(update(submissions).where(submissions.c.id==sub['id']).values(data=json.dumps(regraded,ensure_ascii=False)))
  return jsonify(ok=True,updatedAssignments=len(targets),regradedSubmissions=len(planned))
 @app.post('/api/exams/<rid>/update-assignment')
 def update_assigned_exam(rid):
  require_member()
  r=one(records,and_(records.c.id==rid,records.c.kind=='assignment'))
  if not r:fail('Không tìm thấy đề.',404)
  assess(r)
  if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246850)'))
  g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
  r=g.db.execute(select(records).where(records.c.id==rid).with_for_update()).mappings().first()
  if not r:fail('Không tìm thấy đề.',404)
  old=json.loads(r['data'])
  if request.form.get('expectedUpdatedAt') and request.form['expectedUpdatedAt']!=(old.get('updatedAt') or r['created_at']):
   fail('Đề vừa được cập nhật ở phiên khác. Mở lại đề trước khi sửa.',409)
  try:data=json.loads(request.form.get('data','{}'))
  except ValueError:fail('Nội dung đề chưa hợp lệ.')
  if not isinstance(data,dict):fail('Nội dung đề chưa hợp lệ.')
  data['title']=text(data.get('title'));data['body']=text(data.get('body',''),20000,False)
  if 'answerGuide' in data:data['answerGuide']=text(data['answerGuide'],30000,False)
  validate_exam_data(data)
  subs=[sub for sub in rows(submissions) if sub['assignment_id']==rid]
  try:check_update(old,data,bool(subs))
  except ValueError as error:fail(str(error),409)
  if not matches_grade(data,get_course(r['course_id'])):fail('Khối đề mới không khớp lớp đã giao.',409)
  data['file']=old.get('file')
  for variant in data.get('variants',[]):
   variant['file']=next((item.get('file') for item in old.get('variants',[]) if item['code']==variant['code']),None)
  changes={key:data[key] for key in ['title','body','grade','minutes','questions','essays','variants','tfScoring','composed','source','answerGuide'] if key in data}
  changes['updatedAt']=now()
  fresh=copy_exam_data({**old,**changes},rid)
  planned=[]
  for sub in subs:
   try:planned.append((sub,regrade_submission(json.loads(sub['data']),sub['created_at'],old,fresh,score_updated)))
   except ValueError as error:fail(str(error),409)
  g.db.execute(update(records).where(records.c.id==rid).values(data=json.dumps(fresh,ensure_ascii=False)))
  for sub,regraded in planned:
   g.db.execute(update(submissions).where(submissions.c.id==sub['id']).values(data=json.dumps(regraded,ensure_ascii=False)))
  return jsonify(ok=True,updatedAssignments=1,regradedSubmissions=len(planned))
 @app.get('/api/submissions/<sid>/files/<fid>')
 def submission_attachment(sid,fid):
  require_member();sub=one(submissions,submissions.c.id==sid)
  if not sub:fail('Không tìm thấy bài nộp.',404)
  r=one(records,records.c.id==sub['assignment_id']);c=assess(r) if g.member['role']=='teacher' and r['author_id']==g.member['id'] else read(r['course_id'])
  if g.member['role']=='student' and sub['member_id']!=g.member['id']:fail('Bạn không được xem bài nộp này.',403)
  if not one(enrollments,and_(enrollments.c.course_id==r['course_id'],enrollments.c.member_id==sub['member_id'])):fail('Học sinh đã rút khỏi lớp.',403)
  file=one(submission_files,and_(submission_files.c.id==fid,submission_files.c.submission_id==sid))
  if not file:fail('Không tìm thấy file.',404)
  return send_file(io.BytesIO(file['content']),mimetype=file['mime'],download_name=file['name'],as_attachment=not(request.args.get('preview')=='1' and (file['mime']=='application/pdf' or file['mime'].startswith('image/'))),max_age=0)
 @app.post('/api/exams/<rid>/resources')
 def upload_exam_resource(rid):
  r=one(records,and_(records.c.id==rid,records.c.kind=='assignment'))
  if not r:fail('Không tìm thấy đề.',404)
  r=own_source(r);rid=r['id']
  if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246850)'))
  kind=request.form.get('kind')
  if kind not in ['answer','solution']:fail('Loại tài liệu chưa hợp lệ.')
  source=request.files.get('file')
  if source and Path(source.filename or '').suffix.lower()=='.docx':file=exam_upload(source)
  else:
   try:file=read_attachment(source)
   except ValueError as error:fail(str(error))
  g.db.execute(select(courses).where(courses.c.id==r['course_id']).with_for_update()).first()
  r=g.db.execute(select(records).where(records.c.id==rid).with_for_update()).mappings().first();d=json.loads(r['data'])
  if engine.dialect.name=='postgresql':g.db.execute(sql_text('SELECT pg_advisory_xact_lock(719246831)'))
  old=one(exam_resources,and_(exam_resources.c.record_id==rid,exam_resources.c.kind==kind))
  provider=use_exam_object_storage(file)
  if not provider and stored_file_bytes()-(old['size'] if old else 0)+file['size']>250*1024*1024:fail('Kho tệp đã đạt 250 MB.')
  slot='resource:'+kind;old_object=one(exam_object_files,and_(exam_object_files.c.record_id==rid,exam_object_files.c.slot==slot))
  g.db.execute(delete(exam_resources).where(and_(exam_resources.c.record_id==rid,exam_resources.c.kind==kind)))
  if provider:
   new_object=save_exam_object(rid,slot,file)
   g.db.execute(delete(exam_object_files).where(and_(exam_object_files.c.record_id==rid,exam_object_files.c.slot==slot)))
   g.db.execute(insert(exam_object_files).values(**new_object))
   if old_object:schedule_external_delete(old_object['storage_key'])
  else:
   if old_object:
    g.db.execute(delete(exam_object_files).where(exam_object_files.c.id==old_object['id']))
    delete_external_exam_object(old_object['storage_key'])
   g.db.execute(insert(exam_resources).values(id=uid(),record_id=rid,kind=kind,**{k:file[k] for k in ['name','mime','size','content']}))
  d['updatedAt']=now();d.setdefault('resources',{})[kind]={**{k:file[k] for k in ['name','mime','size']},'url':'/api/exams/'+rid+'/resources/'+kind}
  g.db.execute(update(records).where(records.c.id==rid).values(data=json.dumps(d,ensure_ascii=False)));propagate_source_metadata(rid,{'resources':d['resources'],'updatedAt':d['updatedAt']});return jsonify(ok=True)
 @app.get('/api/exams/<rid>/resources/<kind>')
 def download_exam_resource(rid,kind):
  require_member();r=one(records,and_(records.c.id==rid,records.c.kind=='assignment'))
  if not r:fail('Không tìm thấy đề.',404)
  c=exam_read(r);d=json.loads(r['data'])
  if g.member['role']=='student' and (not d.get('allowViewAnswers',False) or not one(submissions,and_(submissions.c.assignment_id==rid,submissions.c.member_id==g.member['id']))):fail('Đáp án chưa được công bố cho bạn.',403)
  object_response=send_external_exam_object(d.get('bankSourceId') or rid,'resource:'+kind,inline=False)
  if object_response:return object_response
  file=one(exam_resources,and_(exam_resources.c.record_id==(d.get('bankSourceId') or rid),exam_resources.c.kind==kind))
  if not file:fail('Không tìm thấy tài liệu.',404)
  return send_file(io.BytesIO(file['content']),mimetype=file['mime'],download_name=file['name'],as_attachment=True,max_age=0)
 @app.get('/api/exams/<rid>/files/<code>')
 def variant_file(rid,code):
  require_member();r=one(records,and_(records.c.id==rid,records.c.kind=='assignment'))
  if not r:fail('Không tìm thấy đề.',404)
  c=exam_read(r);d=json.loads(r['data']);student=g.member['role']=='student'
  if student and d.get('opensAt') and time.time()<parse_date(d['opensAt']):fail('Chưa đến giờ mở đề.',403)
  if student and assigned_exam(d,rid,g.member['id']).get('examCode')!=code:fail('Bạn không được xem mã đề khác.',403)
  object_record=d.get('bankSourceId') or rid
  stored=one(exam_object_files,and_(exam_object_files.c.record_id==object_record,exam_object_files.c.slot=='variant:'+code)) if student else None
  f=one(exam_files,and_(exam_files.c.record_id==object_record,exam_files.c.code==code))
  if student:
   mime=(stored or f or {}).get('mime','')
   if not stored and not f:fail('Không tìm thấy tệp mã đề.',404)
   if mime!='application/pdf':fail('Mã đề này chưa ở định dạng PDF để xem trực tiếp. Vui lòng liên hệ giáo viên.',415)
   inline=True
  else:inline=request.args.get('preview')=='1'
  object_response=send_external_exam_object(object_record,'variant:'+code,inline=inline)
  if object_response:
   if student:
    object_response.headers['X-Content-Type-Options']='nosniff'
    object_response.headers['Cache-Control']='private, no-store, max-age=0'
   return object_response
  if not f:fail('Không tìm thấy tệp mã đề.',404)
  inline=inline and f['mime']=='application/pdf'
  response=send_file(io.BytesIO(f['content']),mimetype=f['mime'],download_name=f['name'],as_attachment=not inline,max_age=0)
  if student:
   response.headers['X-Content-Type-Options']='nosniff'
   response.headers['Cache-Control']='private, no-store, max-age=0'
  return response
 @app.get('/api/drive/oauth/start')
 def drive_oauth_start():
  require_member();admin();client_id,client_secret=drive_client_config()
  if not client_id or not client_secret:fail('Thiếu GOOGLE_DRIVE_CLIENT_ID hoặc GOOGLE_DRIVE_CLIENT_SECRET trên Render.',503)
  state=secrets.token_urlsafe(32);expires=int(time.time())+600
  payload=state+'.'+str(expires);signature=hmac.new(app.config['SECRET_KEY'].encode(),payload.encode(),hashlib.sha256).hexdigest()
  redirect_uri=request.host_url.rstrip('/')+'/api/drive/oauth/callback'
  query=urllib.parse.urlencode({'client_id':client_id,'redirect_uri':redirect_uri,'response_type':'code','scope':'https://www.googleapis.com/auth/drive.file','access_type':'offline','prompt':'consent','include_granted_scopes':'true','state':payload+'.'+signature})
  response=make_response('',302);response.headers['Location']='https://accounts.google.com/o/oauth2/v2/auth?'+query
  response.set_cookie('school_drive_oauth_state',payload+'.'+signature,max_age=600,httponly=True,secure=True,samesite='Lax',path='/api/drive/oauth')
  return response
 @app.get('/api/drive/oauth/callback')
 def drive_oauth_callback():
  require_member();admin();provided=request.args.get('state','');saved=request.cookies.get('school_drive_oauth_state','')
  try:
   state,expires,signature=provided.rsplit('.',2);payload=state+'.'+expires
   valid=int(expires)>=int(time.time()) and hmac.compare_digest(provided,saved) and hmac.compare_digest(signature,hmac.new(app.config['SECRET_KEY'].encode(),payload.encode(),hashlib.sha256).hexdigest())
  except (ValueError,TypeError):valid=False
  if not valid:fail('Phiên kết nối Google Drive hết hạn hoặc không hợp lệ. Hãy bắt đầu kết nối lại.',403)
  if request.args.get('error'):fail('Google không cấp quyền truy cập Drive: '+text(request.args.get('error'),200),403)
  code=request.args.get('code','');client_id,client_secret=drive_client_config()
  if not code or not client_id or not client_secret:fail('Thiếu mã xác thực hoặc cấu hình OAuth.',400)
  redirect_uri=request.host_url.rstrip('/')+'/api/drive/oauth/callback'
  try:tokens=drive_exchange_code(code,client_id,client_secret,redirect_uri)
  except DriveError as error:fail('Không hoàn tất xác thực Google Drive: '+str(error),503)
  refresh=tokens.get('refresh_token') or drive_refresh_token()
  if not refresh:fail('Google không trả refresh token. Hãy thu hồi quyền ứng dụng trong tài khoản Google rồi kết nối lại.',503)
  encrypted=drive_token_fernet(os.getenv('GOOGLE_DRIVE_TOKEN_KEY','').strip() or app.config['SECRET_KEY']).encrypt(refresh.encode()).decode()
  existing=one(integrations,integrations.c.id=='google_drive_refresh_token')
  if existing:g.db.execute(update(integrations).where(integrations.c.id=='google_drive_refresh_token').values(value=encrypted,updated_at=now()))
  else:g.db.execute(insert(integrations).values(id='google_drive_refresh_token',value=encrypted,updated_at=now()))
  response=make_response('<!doctype html><meta charset=utf-8><title>Đã kết nối Google Drive</title><h2>Đã kết nối Google Drive thành công.</h2><p>Bạn có thể đóng trang này và quay lại cổng nhà trường.</p>')
  response.delete_cookie('school_drive_oauth_state',path='/api/drive/oauth');return response
 @app.get('/api/drive/status')
 def drive_status():
  require_member();admin();client_id,client_secret=drive_client_config()
  connected=bool(drive_refresh_token())
  return jsonify(connected=connected,configured=bool(client_id and client_secret),callbackUrl=request.host_url.rstrip('/')+'/api/drive/oauth/callback',storage='Google Drive' if connected else ('Cloudflare R2' if r2_config_state()=='ready' else 'Database fallback'))
 @app.post('/api/admin/migrate-exam-pdfs-to-drive')
 def migrate_exam_pdfs_to_drive():
  require_member();admin()
  if not os.getenv('GOOGLE_DRIVE_FOLDER_ID','').strip():fail('Chưa cấu hình thư mục Google Drive đích.',503)
  token=drive_access_token();payload=body();limit=payload.get('limit',5)
  if type(limit) is not int or not 1<=limit<=5:fail('Mỗi đợt chỉ được chuyển từ 1 đến 5 tệp.',400)
  legacy=g.db.execute(select(exam_files).where(exam_files.c.mime=='application/pdf').order_by(exam_files.c.id)).mappings().all()
  results=[];uploaded_count=0
  for old in legacy:
   slot='variant:'+str(old['code'])
   existing=one(exam_object_files,and_(exam_object_files.c.record_id==old['record_id'],exam_object_files.c.slot==slot))
   source=bytes(old['content'])
   if existing:
    if not existing['storage_key'].startswith('gdrive:'):
     results.append({'file':old['name'],'status':'conflict','message':'Đã có đối tượng lưu trữ khác; giữ nguyên bản gốc.'});continue
    try:
     copied=drive_download_file(token,existing['storage_key'][7:])
     same=(len(copied)==len(source) and hmac.compare_digest(hashlib.sha256(copied).digest(),hashlib.sha256(source).digest()))
     results.append({'file':old['name'],'status':'already_verified' if same else 'verification_failed','size':len(source)})
    except DriveError as error:results.append({'file':old['name'],'status':'read_failed','message':str(error)})
    continue
   if uploaded_count>=limit:continue
   file_id=''
   try:
    info=drive_upload_file(token,old['name'],old['mime'],source,os.getenv('GOOGLE_DRIVE_FOLDER_ID','').strip())
    file_id=info['id'];key='gdrive:'+file_id
    copied=drive_download_file(token,file_id)
    digest=hashlib.sha256(source).digest()
    if len(copied)!=len(source) or not hmac.compare_digest(hashlib.sha256(copied).digest(),digest):
     try:drive_delete_file(token,file_id)
     except Exception:logging.exception('Could not remove unverified migration upload %s',file_id)
     results.append({'file':old['name'],'status':'verification_failed','size':len(source)});uploaded_count+=1;continue
    values={'id':uid(),'record_id':old['record_id'],'slot':slot,'storage_key':key,'name':old['name'],'mime':old['mime'],'size':old['size']}
    inserted=False
    for attempt in range(4):
     try:
      # Isolate each metadata write from the long-lived request transaction.
      with engine.begin() as migration_db:
       migration_db.execute(insert(exam_object_files).values(**values))
      inserted=True
      break
     except Exception as db_error:
      sqlstate=getattr(getattr(db_error,'orig',None),'sqlstate',None)
      if sqlstate in ('40P01','40001') and attempt<3:
       time.sleep(0.15*(2**attempt))
       continue
      if sqlstate=='23505':
       # Another administrator request may have completed the same file.
       with engine.connect() as check_db:
        concurrent=check_db.execute(select(exam_object_files).where(and_(exam_object_files.c.record_id==old['record_id'],exam_object_files.c.slot==slot))).mappings().first()
       if concurrent and concurrent['storage_key'].startswith('gdrive:'):
        concurrent_bytes=drive_download_file(token,concurrent['storage_key'][7:])
        if len(concurrent_bytes)==len(source) and hmac.compare_digest(hashlib.sha256(concurrent_bytes).digest(),digest):
         drive_delete_file(token,file_id);file_id=''
         results.append({'file':old['name'],'status':'already_verified','size':len(source)})
         inserted=True
         break
      raise
    if not inserted:raise RuntimeError('Không thể ghi nhận tệp sau các lần thử lại.')
    if file_id:
     g.external_uploads.append(key)
     results.append({'file':old['name'],'status':'migrated_and_verified','size':len(source),'sha256':hashlib.sha256(source).hexdigest()})
   except Exception as error:
    if file_id:
     try:drive_delete_file(token,file_id)
     except Exception:logging.exception('Could not clean failed migration upload %s',file_id)
    logging.exception('Legacy exam PDF migration failed for %s',old['id'])
    results.append({'file':old['name'],'status':'failed','message':str(error)})
   uploaded_count+=1
  remaining=0
  for old in legacy:
   slot='variant:'+str(old['code'])
   if not one(exam_object_files,and_(exam_object_files.c.record_id==old['record_id'],exam_object_files.c.slot==slot)):remaining+=1
  return jsonify(processed=uploaded_count,results=results,legacyPdfCount=len(legacy),remaining=remaining,originalsPreserved=True)
 @app.post('/api/admin/cleanup-verified-exam-pdfs')
 def cleanup_verified_exam_pdfs():
  require_member();admin()
  if not os.getenv('GOOGLE_DRIVE_FOLDER_ID','').strip():fail('Chưa cấu hình thư mục Google Drive đích.',503)
  token=drive_access_token()
  legacy=g.db.execute(select(exam_files).where(exam_files.c.mime=='application/pdf').order_by(exam_files.c.id)).mappings().all()
  results=[];deleted=0
  for old in legacy:
   slot='variant:'+str(old['code'])
   stored=one(exam_object_files,and_(exam_object_files.c.record_id==old['record_id'],exam_object_files.c.slot==slot))
   if not stored or not stored['storage_key'].startswith('gdrive:'):
    results.append({'file':old['name'],'status':'not_on_drive'});continue
   source=bytes(old['content'])
   try:
    copied=drive_download_file(token,stored['storage_key'][7:])
   except DriveError as error:
    results.append({'file':old['name'],'status':'drive_read_failed','message':str(error)});continue
   digest=hashlib.sha256(source).digest()
   if len(copied)!=len(source) or not hmac.compare_digest(hashlib.sha256(copied).digest(),digest):
    results.append({'file':old['name'],'status':'verification_failed','size':len(source)});continue
   removed=False
   for attempt in range(4):
    try:
     with engine.begin() as cleanup_db:
      current=cleanup_db.execute(select(exam_files).where(exam_files.c.id==old['id'])).mappings().first()
      if not current:
       removed=True
       break
      # Recheck metadata pointer immediately before deleting the PostgreSQL copy.
      current_object=cleanup_db.execute(select(exam_object_files).where(and_(exam_object_files.c.record_id==old['record_id'],exam_object_files.c.slot==slot))).mappings().first()
      if not current_object or current_object['storage_key']!=stored['storage_key']:
       raise RuntimeError('Liên kết Google Drive đã thay đổi; không xóa bản gốc.')
      current_bytes=bytes(current['content'])
      if len(current_bytes)!=len(copied) or not hmac.compare_digest(hashlib.sha256(current_bytes).digest(),hashlib.sha256(copied).digest()):
       raise RuntimeError('Bản gốc thay đổi trong lúc xác minh; không xóa.')
      cleanup_db.execute(delete(exam_files).where(exam_files.c.id==old['id']))
     removed=True
     break
    except Exception as db_error:
     sqlstate=getattr(getattr(db_error,'orig',None),'sqlstate',None)
     if sqlstate in ('40P01','40001') and attempt<3:
      time.sleep(0.15*(2**attempt));continue
     logging.exception('Verified PDF cleanup failed for %s',old['id'])
     break
   if removed:
    deleted+=1;results.append({'file':old['name'],'status':'original_removed_after_verification','size':len(source),'sha256':hashlib.sha256(source).hexdigest()})
   else:results.append({'file':old['name'],'status':'cleanup_failed'})
  remaining=g.db.execute(select(func.count()).select_from(exam_files).where(exam_files.c.mime=='application/pdf')).scalar_one()
  return jsonify(deleted=deleted,remaining=remaining,results=results,driveFilesPreserved=True,onlyVerifiedOriginalsRemoved=True)
 @app.get('/api/exams/key-template')
 def exam_key_template():
  from openpyxl import Workbook
  require_member()
  if g.member['role']=='student':fail('Chỉ giáo viên dùng mẫu đáp án.',403)
  wb=Workbook();ws=wb.active;ws.title='Đáp án TN Maker';ws.append(['Câu\\Mã Đề','101','102','103','104'])
  for count,answer in [(12,'A'),(4,'ĐĐSS'),(6,'0,25')]:
   for number in range(1,count+1):ws.append([number]+[answer]*4)
  ws.freeze_panes='B2'
  for col in 'ABCDE':ws.column_dimensions[col].width=22
  out=io.BytesIO();wb.save(out);out.seek(0)
  return send_file(out,as_attachment=True,download_name='mau-dap-an-tn-maker.xlsx')
 @app.post('/api/exams/keys')
 def exam_keys():
  teach(text(request.form.get('courseId')));file=request.files.get('file')
  if not file or not file.filename.lower().endswith('.xlsx'):fail('Chọn file đáp án TN Maker .xlsx.')
  raw=file.stream.read(2*1024*1024+1)
  if len(raw)>2*1024*1024:fail('File đáp án tối đa 2 MB.')
  try:
   return jsonify(rows=read_answer_keys(raw))
  except ValueError as error:fail(str(error))
  except Exception:fail('Không đọc được Excel đáp án. Hãy dùng file TN Maker .xlsx không có mật khẩu.')
 @app.post('/api/exams/inspect')
 def inspect_exam():
  teach(text(request.form.get('courseId')));uploaded=exam_upload(request.files.get('file'))
  return jsonify(**{k:uploaded[k] for k in ['name','mime','size','preview']})
 @app.post('/api/exams/convert')
 def convert_exam_word():
  teach(text(request.form.get('courseId')));file=request.files.get('file')
  if not file or not file.filename.lower().endswith('.docx'):fail('Chọn đề Word .docx để chuyển sang PDF.')
  uploaded=exam_upload(file)
  response=send_file(io.BytesIO(uploaded['content']),mimetype='application/pdf',download_name=uploaded['name'],as_attachment=True,max_age=0)
  response.headers['Cache-Control']='no-store'
  return response
 @app.post('/api/outlines')
 def save_outline():
  p=body();cid=text(p.get('courseId'));c=teach(cid);d=outline_data(p.get('data') or {});d['subject']=c['subject'];rid=text(p.get('id')) if p.get('id') else uid();existing=one(records,records.c.id==rid)
  if existing:
   if existing['kind']!='outline':fail('Không tìm thấy đề cương.',404)
   teach(existing['course_id'])
   g.db.execute(update(records).where(records.c.id==rid).values(course_id=cid,data=json.dumps(d,ensure_ascii=False)))
  else:g.db.execute(insert(records).values(id=rid,course_id=cid,kind='outline',author_id=g.member['id'],data=json.dumps(d,ensure_ascii=False),created_at=now()))
  return jsonify(ok=True,id=rid)
 @app.post('/api/outlines/export')
 def export_outline_draft():
  from exam_export import standalone_outline_doc
  p=body();c=teach(text(p.get('courseId')));d=outline_data(p.get('data') or {});d['subject']=c['subject']
  return send_file(io.BytesIO(standalone_outline_doc(d)),as_attachment=True,download_name='de-cuong-on-tap.docx')
 @app.get('/api/outlines/<rid>/word')
 def export_saved_outline(rid):
  from exam_export import standalone_outline_doc
  require_member();r=one(records,and_(records.c.id==rid,records.c.kind=='outline'))
  if not r:fail('Không tìm thấy đề cương.',404)
  read(r['course_id']);d=json.loads(r['data'])
  if g.member['role']=='student' and not d.get('published'):fail('Đề cương chưa công bố.',403)
  return send_file(io.BytesIO(standalone_outline_doc(d)),as_attachment=True,download_name='de-cuong-on-tap.docx')
 @app.post('/api/exams/export')
 def export_exam():
  from exam_export import export_pack,outline_doc
  p=body();c=staff_course(text(p.get('courseId')));d=p.get('data')
  if not isinstance(d,dict) or not d.get('composed'):fail('Cần đề soạn trực tiếp để xuất tệp.')
  d['title']=text(d.get('title'));d['body']=text(d.get('body',''),12000,False)
  validate_exam_data(d);d['subject']=c['subject']
  if p.get('format')=='outline':return send_file(io.BytesIO(outline_doc(d)),mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document',as_attachment=True,download_name='de-cuong.docx')
  return send_file(io.BytesIO(export_pack(d)),mimetype='application/zip',as_attachment=True,download_name='bo-de-kiem-tra.zip')
 @app.get('/api/exams/<rid>/file')
 def exam_file(rid):
  require_member();r=one(records,and_(records.c.id==rid,records.c.kind=='assignment'))
  if not r:fail('Không tìm thấy đề.',404)
  c=exam_read(r);d=json.loads(r['data']);student=g.member['role']=='student'
  if student and d.get('opensAt') and time.time()<parse_date(d['opensAt']):fail('Chưa đến giờ mở đề.',403)
  object_record=d.get('bankSourceId') or rid
  slot='main';stored=one(exam_object_files,and_(exam_object_files.c.record_id==object_record,exam_object_files.c.slot==slot))
  f=None
  # Uploaded multi-code exams store each PDF under variant:<code>, not main.
  # Students may only resolve their assigned code; staff preview the first
  # variant, which is also the file exposed as d.file in the assignment card.
  code=assigned_exam(d,rid,g.member['id']).get('examCode') if student else ''
  if not student and d.get('source')=='uploaded' and d.get('variants'):
   code=str(d['variants'][0].get('code') or '')
  if not stored and code:
   variant_slot='variant:'+code
   variant_stored=one(exam_object_files,and_(exam_object_files.c.record_id==object_record,exam_object_files.c.slot==variant_slot))
   variant_file=one(exam_files,and_(exam_files.c.record_id==object_record,exam_files.c.code==code))
   if variant_stored:
    slot=variant_slot;stored=variant_stored
   elif variant_file and variant_file.get('content'):
    slot=variant_slot;f=variant_file
  if student:
   if not stored and not f:
    library=one(library_files,library_files.c.record_id==rid) or one(library_files,library_files.c.record_id==object_record)
    if library and library.get('content'):f=library
   mime=(stored or f or {}).get('mime','')
   if not stored and not f:fail('Không tìm thấy nội dung PDF của đề trong kho lưu trữ. Vui lòng báo giáo viên/quản trị kiểm tra tệp gốc.',404)
   if mime!='application/pdf':fail('Đề này chưa ở định dạng PDF để xem trực tiếp. Vui lòng liên hệ giáo viên.',415)
   inline=True
  else:
   if not stored and not f:
    library=one(library_files,library_files.c.record_id==rid) or one(library_files,library_files.c.record_id==object_record)
    if library and library.get('content'):f=library
   inline=request.args.get('preview')=='1'
  object_response=send_external_exam_object(object_record,slot,inline=inline)
  if object_response:
   if student:
    object_response.headers['X-Content-Type-Options']='nosniff'
    object_response.headers['Cache-Control']='private, no-store, max-age=0'
   return object_response
  if not f:fail('Không tìm thấy nội dung tệp đề trong kho lưu trữ.',404)
  inline=inline and f['mime']=='application/pdf'
  response=send_file(io.BytesIO(f['content']),mimetype=f['mime'],download_name=f['name'],as_attachment=not inline,max_age=0)
  if student:
   response.headers['X-Content-Type-Options']='nosniff'
   response.headers['Cache-Control']='private, no-store, max-age=0'
  return response
 def teacher_lesson_plan():return send_from_directory(app.static_folder,'so-ke-hoach.html',max_age=0)
 @app.get('/')
 def index():return send_from_directory(app.static_folder,'index.html')
 @app.get('/assets/<path:name>')
 def assets(name):return send_from_directory(Path(app.static_folder)/'assets',name,max_age=31536000)
 return app
