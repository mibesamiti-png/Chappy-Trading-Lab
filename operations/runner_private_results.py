"""Immutable local result bindings. No network, public payload or path input.

The trusted host chooses its existing private project directory. External AI
access and scientific execution still require their own permissions.
"""
import hashlib
import json
import os
import re

from runner_job_controller import _directory, _read, _once


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=True,
                                    allow_nan=False,separators=(',',':')).encode()).hexdigest()


def _folder(root,name):
    path=_directory(root)/name
    path.mkdir(exist_ok=True)
    return _directory(path)


def _id(value,pattern):
    if type(value) is not str or re.fullmatch(pattern,value) is None:
        raise ValueError('PRIVATE_RESULT_ID')
    return value


def _binding(run_id,job_id,input_sha256,digest):
    return dict(schema=1,scope='PRIVATE_LOCAL_ONLY',run_id=run_id,job_id=job_id,
                input_sha256=input_sha256,result_sha256=digest,
                external_ai_access='NOT_AUTHORIZED')


def _check_object(path,digest):
    value=_read(path)
    if type(value) is not dict or _digest(value)!=digest:
        raise ValueError('PRIVATE_RESULT_HASH')
    return value


def save_result(root,run_id,job_id,input_sha256,result):
    """Bind one existing input/plan digest to its private JSON result.

    Never rebind a completed job. An interrupted object write fails closed;
    an object saved before the binding can be adopted only by exact equality.
    """
    _id(run_id,r'[0-9a-f]{32}')
    _id(job_id,r'[0-9a-f]{32}-[1-4]')
    _id(input_sha256,r'[0-9a-f]{64}')
    if type(result) is not dict:
        raise ValueError('PRIVATE_RESULT_SCHEMA')
    digest=_digest(result)
    folder=_folder(root,'private_runner_results.local')
    objects=_folder(folder,'objects')
    bindings=_folder(folder,'bindings')
    object_path=objects/(digest+'.local.json')
    binding_path=bindings/(run_id+'_'+job_id+'.local.json')
    binding=_binding(run_id,job_id,input_sha256,digest)
    # Once bound, a missing or changed object is a review condition, not a
    # reason to recreate a supposedly completed result.
    if os.path.lexists(binding_path):
        if _digest(_read(binding_path))!=_digest(binding):
            raise ValueError('PRIVATE_RESULT_REBIND')
        _check_object(object_path,digest)
        return binding
    try:
        _once(object_path,result)
    except FileExistsError:
        pass
    _check_object(object_path,digest)
    try:
        _once(binding_path,binding)
    except FileExistsError:
        pass
    if _digest(_read(binding_path))!=_digest(binding):
        raise ValueError('PRIVATE_RESULT_REBIND')
    _check_object(object_path,digest)
    return binding


def read_result(root,run_id,job_id,input_sha256):
    """Local host read only, requiring exact input binding and object hash."""
    _id(run_id,r'[0-9a-f]{32}')
    _id(job_id,r'[0-9a-f]{32}-[1-4]')
    _id(input_sha256,r'[0-9a-f]{64}')
    folder=_directory(root)/'private_runner_results.local'
    bindings=_directory(folder/'bindings')
    binding=_read(bindings/(run_id+'_'+job_id+'.local.json'))
    if type(binding) is not dict:
        raise ValueError('PRIVATE_RESULT_BINDING')
    digest=_id(binding.get('result_sha256'),r'[0-9a-f]{64}')
    if _digest(binding)!=_digest(_binding(run_id,job_id,input_sha256,digest)):
        raise ValueError('PRIVATE_RESULT_BINDING')
    return _check_object(_directory(folder/'objects')/(digest+'.local.json'),digest)


def save_continuation_results(root,grant,runtime):
    """Register only fixed existing continuation receipts; never scan data paths."""
    root=_directory(root)
    count=0
    for window in range(1,grant['windows']+1):
        folder=root/('continuation_window_%02d'%window)
        if not folder.exists():
            continue
        _directory(folder)
        for batch in range(1,4):
            path=runtime['seq_batch_path'](folder,batch)
            if not path.exists():
                continue
            _directory(path)
            for number in range(1,5):
                result_file=path/('remote_sequence_v2_%d_result.local.json'%number)
                if not result_file.exists():
                    continue
                result=_read(result_file)
                if (type(result) is not dict or result.get('sequence')!=number or
                        result.get('scope')!='SYNTHETIC_ONLY' or
                        result.get('scientific_research_authorized') is not False or
                        result.get('market_member_reads')!=0 or
                        result.get('holdout_evaluation')!='NOT_PERFORMED'):
                    raise ValueError('PRIVATE_RESULT_SCOPE')
                session=_id(result.get('session_id'),r'[0-9a-f]{32}')
                save_result(root,grant['grant_id'],session+'-'+str(number),
                            result.get('command_sha256'),result)
                count+=1
    return count
