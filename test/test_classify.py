import json, os, sys, tempfile, subprocess, threading, http.server, socketserver

# unit tests for classify (no server/Lean needed)
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from kimina_batch import classify, STATUS_OK, STATUS_INFRA_ERROR, STATUS_OOM, STATUS_SORRY, STATUS_TIMEOUT, STATUS_ELAB_ERROR

def t(name, resp, want_status, want_cause=None):
    s, detail, cause = classify(resp)
    assert s == want_status, (name, s, want_status, detail, cause)
    if want_cause is not None:
        assert cause == want_cause, (name, cause, want_cause)
    print('OK', name)

# 1. REPL Error shape must NOT be ok
t('repl_error_message', {'response': {'message': 'Unknown environment.'}, 'error': None}, STATUS_INFRA_ERROR, 'repl_error_message')
# 2. missing response must NOT be ok
t('missing_response_null', {'response': None, 'error': None}, STATUS_INFRA_ERROR, 'missing_response')
t('missing_response_absent', {'error': None}, STATUS_INFRA_ERROR, 'missing_response')
# 3. empty object response must NOT be ok
t('empty_response_obj', {'response': {}, 'error': None}, STATUS_INFRA_ERROR, 'unrecognized_response_shape')
# 4. valid ok
t('valid_ok', {'response': {'env': 1, 'messages': []}, 'error': None}, STATUS_OK, None)
# 5. sorry
t('sorry', {'response': {'env': 1, 'messages': [{'severity':'warning','data':'sorry'}], 'sorries':[{'goal':'x'}]}, 'error': None}, STATUS_SORRY, 'sorry')
# 6. timeout
t('timeout', {'error': 'timeout', 'response': None}, STATUS_TIMEOUT, 'timeout')
# 7. oom explicit
t('oom_explicit', {'error': 'REPL process produced no output (exit=-9); possible OOM/RLIMIT_AS or crash', 'response': None}, STATUS_OOM, 'repl_killed_by_rlimit')
# 8. ambiguous no-output -> infra_error (NOT oom)
t('ambiguous_exit_none', {'error': 'REPL process produced no output (exit=None)', 'response': None}, STATUS_INFRA_ERROR, 'repl_no_output_exit')
# 9. positive-evidence exit code -> oom
t('oom_exit_137', {'error': 'REPL process produced no output (exit=137)', 'response': None}, STATUS_OOM, 'repl_no_output_likely_oom')
# 10. segfault negative but not oom code -> infra_error
t('segfault', {'error': 'REPL process produced no output (exit=-11)', 'response': None}, STATUS_INFRA_ERROR, 'repl_no_output_exit')
# 11. elab error
t('elab', {'response': {'env': 0, 'messages': [{'severity':'error','data':'unknown identifier x'}], 'sorries': []}, 'error': None}, STATUS_ELAB_ERROR, 'lean_error_message')

# 12. malformed message entries must NOT be ok (B1)
t('malformed_msg_empty', {'response': {'env': 1, 'messages': [{}]}, 'error': None}, STATUS_INFRA_ERROR, 'unrecognized_response_shape')
t('malformed_msg_bad_severity', {'response': {'env': 1, 'messages': [{'severity':'bogus','data':'hi'}]}, 'error': None}, STATUS_INFRA_ERROR, 'unrecognized_response_shape')
t('malformed_msg_nonstr_data', {'response': {'env': 1, 'messages': [{'severity':'info','data':123}]}, 'error': None}, STATUS_INFRA_ERROR, 'unrecognized_response_shape')
t('malformed_msg_missing_data', {'response': {'env': 1, 'messages': [{'severity':'error'}]}, 'error': None}, STATUS_INFRA_ERROR, 'unrecognized_response_shape')
# 13. sorry text at any non-error severity -> sorry (never ok)
t('sorry_warning_text', {'response': {'env': 1, 'messages': [{'severity':'warning','data':"declaration uses 'sorry'"}]}, 'error': None}, STATUS_SORRY, 'sorry')
t('sorry_info_text', {'response': {'env': 1, 'messages': [{'severity':'info','data':'sorry'}]}, 'error': None}, STATUS_SORRY, 'sorry')

print('ALL CLASSIFY TESTS PASS')
