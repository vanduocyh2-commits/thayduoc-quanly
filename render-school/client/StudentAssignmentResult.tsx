import React,{useState} from 'react';
import {PublishedAnswers,WorkFiles} from './ExamTaking';
export default function StudentAssignmentResult({submission,exam,score,submittedAt}:any){
 const [showScore,setShowScore]=useState(false);
 const hidden=!!submission.data.scoreHidden;
 const attempts=submission.data.attemptCount||1;
 return <div className="note student-assignment-result">
  <div className="row"><b>{hidden?'Đã nộp · Điểm chưa công bố':score===null?'Đã nộp · Chờ giáo viên chấm':'Đã nộp bài'}</b>
   {!hidden&&<button type="button" className="secondary mini" onClick={()=>setShowScore(v=>!v)} disabled={score===null}>{showScore?'Ẩn điểm':'Xem điểm'}</button>}
  </div>
  {showScore&&<div className="student-score-reveal"><b>Điểm cao nhất: {score}/{exam.gradingScale||10}</b>{submission.data.feedback&&<p>{submission.data.feedback}</p>}</div>}
  <small>Đã làm {attempts} lượt{submission.data.bestAttemptCount?' · Lấy lần '+submission.data.bestAttemptCount:''} · Nộp gần nhất: {submittedAt}</small>
  <WorkFiles files={submission.data.attachments}/>
  {exam.allowViewAnswers&&<PublishedAnswers data={exam}/>}
 </div>;
}
