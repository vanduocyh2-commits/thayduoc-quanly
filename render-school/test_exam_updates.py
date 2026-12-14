from exam_updates import regrade_submission


def test_regrade_mixed_composed_exam_respects_configured_twenty_point_scale():
    submission = {
        'attemptCount': 1,
        'answers': [0],
        'examCode': '101',
        'score': 18,
        'quizScore': 8,
        'essayScore': 10,
        'submittedAt': '2026-12-14T10:00:00Z',
    }
    old = {
        'type': 'mixed',
        'gradingMode': 'auto',
        'composed': True,
        'gradingScale': 20,
        'questions': [{'type': 'quiz', 'points': 10, 'correct': 0}],
    }
    new = {
        **old,
        'questions': [{'type': 'quiz', 'points': 10, 'correct': 1}],
    }

    result = regrade_submission(
        submission,
        '2026-12-14T10:00:00Z',
        old,
        new,
        lambda exam, variant, answers: 10,
    )

    assert result['quizScore'] == 10
    assert result['essayScore'] == 10
    assert result['score'] == 20
    assert result['bestScore'] == 20
    assert result['bestAttemptCount'] == 1


def test_regrade_keeps_manual_grading_unchanged():
    submission = {
        'attemptCount': 1,
        'answers': [0],
        'score': 7,
        'submittedAt': '2026-12-14T10:00:00Z',
    }
    exam = {
        'type': 'quiz',
        'gradingMode': 'manual',
        'composed': True,
        'gradingScale': 10,
        'questions': [{'type': 'quiz', 'points': 10, 'correct': 0}],
    }

    result = regrade_submission(
        submission,
        '2026-12-14T10:00:00Z',
        exam,
        {**exam, 'questions': [{'type': 'quiz', 'points': 10, 'correct': 1}]},
        lambda *_: 0,
    )

    assert result['score'] == 7
    assert result['bestScore'] == 7
