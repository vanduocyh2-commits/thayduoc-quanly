import io
import json

from test_school import state, token
from test_school_workflows import school
from test_exam_code_policy import payload


def test_legacy_main_file_url_resolves_only_the_students_assigned_variant(school):
    admin, clients, ids, course_id, _ = school
    teacher = clients['teacher']
    student = clients['stu1']

    data = payload(
        course_id,
        codePolicy='fixed',
        fixedExamCode='102',
        allowDownload=False,
    )
    data['data']['source'] = 'uploaded'
    upload = {'payload': json.dumps(data)}
    for code in ['101', '102']:
        upload['file_' + code] = (
            io.BytesIO(b'%PDF-1.4\\nsynthetic\\n%%EOF'),
            'exam.pdf',
        )

    created = teacher.post(
        '/api/exams',
        data=upload,
        headers={'Origin': 'http://localhost', 'X-CSRF-Token': token(teacher)},
    )
    assert created.status_code == 200, created.json
    assignment_id = next(
        row['id'] for row in state(teacher)['records']
        if row['kind'] == 'assignment'
    )

    # Older assignment records can still point at the generic /file endpoint,
    # while the actual PDF bytes are stored under the assigned variant slot.
    response = student.get('/api/exams/' + assignment_id + '/file?preview=1')
    assert response.status_code == 200
    assert response.mimetype == 'application/pdf'
    assert 'inline' in response.headers.get('Content-Disposition', '')
    assert 'no-store' in response.headers.get('Cache-Control', '')

    # The generic endpoint must resolve only code 102 assigned to this student.
    assert student.get(
        '/api/exams/' + assignment_id + '/files/101?preview=1'
    ).status_code == 403
