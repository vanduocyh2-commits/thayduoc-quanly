import React,{lazy,Suspense,useState,useEffect,useRef} from 'react';
const ExamPdfView=lazy(()=>import('./ExamPdfView'));
import ExamQuestions,{questionLabel} from './ExamQuestions';
import MathText from './MathText';
import ExamClock from './ExamClock';
import EssayAttachments from './EssayAttachments';
export function WorkFiles({files=[]}:any){return <div className="work-files">{files.map((file:any,i:number)=><div className="note" key={file.url||i}><a href={file.url} target="_blank" rel="noopener noreferrer">↓ {file.name}</a>{file.mime?.startsWith('image/')&&<a href={file.url+'?preview=1'} target="_blank" rel="noopener noreferrer"><img src={file.url+'?preview=1'} alt={file.name}/></a>}</div>)}</div>}
export function PublishedAnswers({data}:any){return <details className="note"><summary>Đáp án và hướng dẫn giải</summary>{data.questions?.filter((q:any)=>q.correct!==undefined).map((q:any,i:number)=><p key={i}><b>{questionLabel(data,q,i)}:</b> {q.type==='truefalse'?q.correct.map((v:boolean,j:number)=>'abcd'[j]+'. '+(v?'Đúng':'Sai')).join('; '):q.type==='short'?q.correct:'ABCD'[q.correct]}</p>)}{data.answerGuide&&<MathText text={data.answerGuide}/>}<div className="toolbar">{Object.entries(data.resources||{}).map(([kind,file]:any)=><a key={kind} href={file.url} target="_blank" rel="noopener noreferrer">↓ {kind==='answer'?'Đáp án':'Hướng dẫn chi tiết'} · {file.name}</a>)}</div>{data.answerNotes&&<MathText text={data.answerNotes}/>}</details>}
export default function ExamTaking({data,files,setFiles,notify,assignmentId,csrf}:any){
 const [attemptExam,setAttemptExam]=useState<any>(null),[started,setStarted]=useState(false),[monitorCount,setMonitorCount]=useState(0),[monitorError,setMonitorError]=useState(''),[autoSubmitting,setAutoSubmitting]=useState(false),[exitWarning,setExitWarning]=useState(false);
 const root=useRef<HTMLDivElement>(null),wasFullscreen=useRef(false),exitPending=useRef(false);data=attemptExam||data;
 useEffect(()=>{if(!started)return;let active=true;if(document.fullscreenElement)wasFullscreen.current=true;
  async function onFullscreenChange(){
   if(document.fullscreenElement){wasFullscreen.current=true;return}
   if(!wasFullscreen.current||exitPending.current||autoSubmitting)return;
   wasFullscreen.current=false;exitPending.current=true;
   try{
    const r=await fetch('/api/exams/'+encodeURIComponent(assignmentId)+'/monitor',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({event:'fullscreen_exit'})});
    const result=await r.json();if(!r.ok)throw Error(result.error||'Không lưu được lịch sử thoát toàn màn hình.');
    if(!active)return;setMonitorCount(result.count||0);
    if(result.autoSubmit){
     setAutoSubmitting(true);setExitWarning(false);notify('Bạn đã thoát toàn màn hình. Hệ thống đang tự động nộp lượt '+result.count+' và chấm các câu đã trả lời.');
     const form=root.current?.closest('form') as HTMLFormElement|null;
     if(form){let hidden=form.querySelector('input[name="autoSubmitted"]') as HTMLInputElement|null;if(!hidden){hidden=document.createElement('input');hidden.type='hidden';hidden.name='autoSubmitted';form.appendChild(hidden)}hidden.value='true';
      form.querySelectorAll('[required]').forEach(el=>el.removeAttribute('required'));setTimeout(()=>form.requestSubmit(),0);
     }else notify('Không tìm thấy biểu mẫu để tự nộp. Vui lòng liên hệ giáo viên.');
    }else {setExitWarning(true);notify('Đã ghi nhận lần thoát toàn màn hình thứ '+result.count+'.');}
   }catch(e:any){if(active)setMonitorError(e.message)}finally{exitPending.current=false}
  }
  document.addEventListener('fullscreenchange',onFullscreenChange);
  return()=>{active=false;document.removeEventListener('fullscreenchange',onFullscreenChange)};
 },[started,assignmentId,csrf,notify,autoSubmitting]);
 function receiveExam(exam:any){
  setAttemptExam(exam);setMonitorCount(exam.monitoring?.fullscreenExits||0);
  if(exam.monitoring?.autoSubmitted&&!autoSubmitting){
   setAutoSubmitting(true);notify('Đã ghi nhận thoát toàn màn hình. Hệ thống sẽ tự nộp lượt hiện tại và chấm các câu đã trả lời.');
   setTimeout(()=>{const form=root.current?.closest('form') as HTMLFormElement|null;if(!form)return;const hidden=form.querySelector('input[name="autoSubmitted"]') as HTMLInputElement|null;if(hidden)hidden.value='true';form.querySelectorAll('[required]').forEach(el=>el.removeAttribute('required'));form.requestSubmit()},0);
  }
 }
 async function beginExam(){
  try{const fullscreenTarget=root.current?.closest('.exam-taking-panel') as HTMLElement|null;if(fullscreenTarget?.requestFullscreen){await fullscreenTarget.requestFullscreen();wasFullscreen.current=!!document.fullscreenElement}else setMonitorError('Trình duyệt này không hỗ trợ toàn màn hình.')}
  catch{setMonitorError('Không thể bật toàn màn hình. Hãy cho phép trình duyệt hoặc nhấn F11.')}
  setStarted(true);
 }
 return <div className="exam-taking" ref={root}>
  {exitWarning&&<div className="exam-exit-warning" role="alertdialog" aria-modal="true" aria-labelledby="exam-exit-warning-title"><section><h3 id="exam-exit-warning-title">Cảnh báo: Bạn đã thoát màn hình thi</h3><p>Bài làm vẫn đang được tính giờ. Bạn cần quay lại toàn màn hình để tiếp tục. Đã thoát {monitorCount} lần. Mỗi lần thoát toàn màn hình, hệ thống tự nộp lượt hiện tại và chấm các câu đã trả lời.</p><div className="toolbar"><button type="button" onClick={async()=>{setExitWarning(false);try{const target=root.current?.closest('.exam-taking-panel') as HTMLElement|null;await target?.requestFullscreen?.()}catch{setMonitorError('Không thể bật lại toàn màn hình. Hãy nhấn F11 hoặc nút Bật lại toàn màn hình.')}}}>Quay lại làm bài</button><button type="button" className="secondary" onClick={()=>setExitWarning(false)}>Đóng cảnh báo</button></div></section></div>}
  {!started?<section className="exam-start-gate"><h3>Sẵn sàng làm bài?</h3><p>Nhấn nút bên dưới để mở toàn màn hình và bắt đầu tính giờ. Hệ thống ghi nhận mỗi lần thoát toàn màn hình.</p><button type="button" onClick={beginExam}>⛶ Bắt đầu làm bài · Bật toàn màn hình</button>{monitorError&&<p role="status" className="exam-clock-error">{monitorError}</p>}</section>:<>
   <div className="exam-monitor-banner"><b>Giám sát toàn màn hình</b><span>Đã thoát: {monitorCount} lần · mỗi lần thoát sẽ tự nộp bài</span>{data.minimumScore>0&&<span>Điểm tối thiểu: {data.minimumScore}/{data.gradingScale||10}</span>}<button type="button" className="secondary mini" onClick={()=>{const target=root.current?.closest('.exam-taking-panel') as HTMLElement|null;target?.requestFullscreen?.()}}>Bật lại toàn màn hình</button></div>
   {monitorError&&<p role="alert" className="exam-clock-error">{monitorError}</p>}
   <input type="hidden" name="autoSubmitted" value="false"/>
   <div className="exam-taking-layout"><section className="exam-paper"><div className="row"><h3>{data.title||'Đề bài'}</h3>{data.examCode&&<b>Mã đề {data.examCode}</b>}</div><MathText text={data.body}/>{(data.file?.mime==='application/pdf'||/\\.pdf$/i.test(data.file?.name||''))?<Suspense fallback={<p role="status">Đang tải các trang đề thi…</p>}><ExamPdfView file={data.file}/></Suspense>:<>{data.file&&data.file.downloadAllowed!==false&&<a href={data.file.url}>Tải đề bài ↓</a>}{data.file?.downloadAllowed===false&&typeof data.file.preview==='string'&&<MathText text={data.file.preview}/>} {data.questions?.map((q:any,i:number)=><div className="question" key={i}><b>Câu {i+1}. {q.points!==undefined&&`(${q.points} điểm)`}</b><MathText text={q.text}/>{q.answers?.map((a:string,j:number)=><div className="exam-answer-line" key={j}><b>{q.type==='truefalse'?'abcd'[j]:'ABCD'[j]}.</b><MathText text={a}/></div>)}</div>)}{data.essays?.map((q:any,i:number)=><div className="question" key={i}><b>Câu {(data.questions?.length||0)+i+1} · Tự luận ({q.points} điểm)</b><MathText text={q.text}/></div>)}</>}</section>
   <section className="exam-response"><div className="exam-response-heading"><h3>Phiếu trả lời</h3><span>{data.examCode?`Mã ${data.examCode}`:data.grade?`Khối ${data.grade}`:''}</span></div>{assignmentId&&<ExamClock assignmentId={assignmentId} csrf={csrf} onExam={receiveExam} onExpire={()=>{const form=root.current?.closest('form') as HTMLFormElement|null;if(!form)return;let hidden=form.querySelector('input[name="timeExpired"]') as HTMLInputElement|null;if(!hidden){hidden=document.createElement('input');hidden.type='hidden';hidden.name='timeExpired';form.appendChild(hidden)}hidden.value='true';form.querySelectorAll('[required]').forEach(el=>el.removeAttribute('required'));notify('Đã hết thời gian làm bài. Hệ thống đang tự động nộp bài.');form.requestSubmit()}}/>}<ExamQuestions data={data} answerOnly allowFiles={files.length>0}/>{data.type!=='quiz'&&<EssayAttachments files={files} setFiles={setFiles} notify={notify}/>}</section>
   </div>
   {autoSubmitting&&<p role="status">Đang tự động nộp bài…</p>}
  </>}
 </div>
}
