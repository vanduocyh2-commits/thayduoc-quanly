import React from 'react';
import MathText from './MathText';
export function questionLabel(data:any,q:any,i:number){const names:any={quiz:'Trắc nghiệm',truefalse:'Đúng / Sai',short:'Trả lời ngắn',essay:'Tự luận'};const kind=q.type||'quiz';return data.source==='uploaded'?names[kind]+' · Câu '+data.questions.slice(0,i+1).filter((r:any)=>(r.type||'quiz')===kind).length:'Câu '+(i+1)}
export function readExamAnswer(f:FormData,q:any,i:number){
 if(q.type==='truefalse')return [0,1,2,3].map(j=>{const v=f.get(`q${i}_${j}`);return v===null?null:v==='true'});
 if(q.type==='short')return String(f.get('q'+i)||'').trim();
 return f.get('q'+i)===null?null:Number(f.get('q'+i));
}
export function answerText(q:any,answer:any){
 if(q.type==='truefalse')return Array.isArray(answer)?answer.map((v,j)=>`${'abcd'[j]}. ${v?'Đúng':'Sai'}`).join('; '):'Chưa trả lời';
 if(q.type==='short')return answer||'Chưa trả lời';
 return q.answers?.[answer]||'Chưa trả lời';
}
export default function ExamQuestions({data,preview=false,answerOnly=false,allowFiles=false}:any){return <>
{data.minutes&&<p className="muted">Thời lượng đề: {data.minutes} phút · Khối {data.grade} · {data.subject}</p>}
{data.questions?.some((q:any)=>q.type==='truefalse')&&<p className={answerOnly?"exam-scoring-note":"note"}>Đúng / Sai: {data.tfScoring==='equal'?'mỗi ý đúng được 25% điểm câu.':'đúng 1/2/3/4 ý được 10% / 25% / 50% / 100% điểm câu.'}</p>}
{data.questions?.map((q:any,i:number)=><React.Fragment key={i}>{answerOnly&&(i===0||(data.questions[i-1].type||'quiz')!==(q.type||'quiz'))&&<h4 className="exam-answer-section">{({quiz:'I. Trắc nghiệm',truefalse:'II. Đúng / Sai',short:'III. Trả lời ngắn'} as any)[q.type||'quiz']}</h4>}<fieldset className={"question "+(answerOnly?"exam-answer-card "+(q.type||"quiz"):"")}><legend className={answerOnly&&(q.type||'quiz')==='quiz'?'exam-screen-reader':''}>{questionLabel(data,q,i)}. {q.points!==undefined&&`(${q.points} điểm)`}</legend>{!answerOnly&&<MathText text={q.text}/>}
{answerOnly&&(q.type||'quiz')==='quiz'?<div className="exam-compact-row"><b aria-hidden="true" className="exam-compact-number">{questionLabel(data,q,i).split(' · ').pop()}</b>{q.answers.map((a:string,j:number)=><label className="exam-choice" key={j}><input type="radio" name={'q'+i} value={j} required={!preview} aria-label={questionLabel(data,q,i)+' · Đáp án '+'ABCD'[j]}/><b>{'ABCD'[j]}</b></label>)}</div>:q.type==='short'?<label>Câu trả lời<input type="text" name={'q'+i} required={!preview} maxLength={200}/></label>:q.type==='truefalse'?q.answers.map((a:string,j:number)=><div key={j}><div className="exam-answer-line"><b>{'abcd'[j]}.</b>{!answerOnly&&<MathText text={a}/>}</div><label><input type="radio" name={`q${i}_${j}`} value="true" required={!preview}/>Đúng</label><label><input type="radio" name={`q${i}_${j}`} value="false" required={!preview}/>Sai</label></div>):q.answers.map((a:string,j:number)=><label className={answerOnly?"exam-choice":""} key={j}><input type="radio" name={'q'+i} value={j} required={!preview}/><b>{'ABCD'[j]}</b>{!answerOnly&&<MathText text={a} inline/>}</label>)}
</fieldset></React.Fragment>)}
{data.type!=='quiz'&&<>{answerOnly&&<h4 className="exam-answer-section">IV. Tự luận</h4>}{!answerOnly&&data.essays?.map((q:any,i:number)=><div className="question" key={i}><b>Câu {(data.questions?.length||0)+i+1} · Tự luận. ({q.points} điểm)</b>{!answerOnly&&<MathText text={q.text}/>}</div>)}<label className={answerOnly?'exam-essay-response':''}>{answerOnly?(data.essays?.length===1?(data.source==='uploaded'?'Câu 1':'Câu '+((data.questions?.length||0)+1)):'Bài làm tự luận · ghi rõ số câu'):'Bài làm tự luận'}<textarea name="text" required={!preview&&!allowFiles} rows={answerOnly?4:10} maxLength={30000} placeholder={answerOnly?'Nhập bài làm hoặc đính kèm file…':'Ghi rõ số câu trước mỗi phần bài làm…'}/></label></>}
</>}
