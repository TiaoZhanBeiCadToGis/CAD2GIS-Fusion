"""Two isolated mode processes; every mode keeps its sequential replay ledger."""
import multiprocessing
from multiprocessing.connection import wait
import os
import subprocess
import sys
import traceback


MODES=('COST','LENGTH')


def _mode_process(connection,worker,request,mode):
    try:
        if request.get('runtime_root'):sys.path.insert(0,request['runtime_root'])
        connection.send(dict(status='PASS',result=worker(request,mode)))
    except BaseException as error:
        connection.send(dict(status='ERROR',error_type=type(error).__name__,error=str(error),traceback=traceback.format_exc()))
    finally:
        connection.close()


def _stop(process):
    process.join(timeout=.2)
    if process.is_alive():
        if os.name=='nt':
            # Keep the normal parent/child tree: stage-level taskkill /T also
            # reaches both modes. On peer failure clean that peer's subtree.
            try:
                subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,
                    creationflags=subprocess.CREATE_NO_WINDOW)
            except (OSError,subprocess.TimeoutExpired):
                pass  # Direct termination below remains available.
        if process.is_alive():process.terminate()
        process.join(timeout=5)
        if process.is_alive():process.kill();process.join(timeout=5)
    process.close()


def run_modes(request,worker,*,workers=2):
    """Return both modes or fail explicitly; never turn a lost worker into PASS."""
    if type(workers)is not int or workers not in(1,2):raise ValueError('WHOLE_REPLAY_WORKERS')
    if workers==1:return {mode:worker(request,mode)for mode in MODES}
    context=multiprocessing.get_context('spawn');processes={};channels={};results={}
    try:
        for mode in MODES:
            receive,send=context.Pipe(duplex=False)
            process=context.Process(target=_mode_process,args=(send,worker,request,mode),name='whole-replay-'+mode)
            processes[mode]=process;channels[mode]=receive
            try:process.start()
            finally:send.close()
        pending=set(MODES)
        while pending:
            ready=wait([channels[mode]for mode in pending],timeout=.2)
            for mode in MODES:
                if mode not in pending:continue
                if channels[mode]in ready:
                    try:message=channels[mode].recv()
                    except (EOFError,OSError)as error:
                        raise RuntimeError('WHOLE_REPLAY_MODE_FAILED:'+mode+':WORKER_CONNECTION_LOST')from error
                    if not isinstance(message,dict)or message.get('status')!='PASS':
                        raise RuntimeError('WHOLE_REPLAY_MODE_FAILED:'+mode+':'+str(message))
                    results[mode]=message['result'];pending.remove(mode)
                elif processes[mode].exitcode is not None:
                    raise RuntimeError('WHOLE_REPLAY_MODE_FAILED:'+mode+':WORKER_EXIT:'+str(processes[mode].exitcode))
        return {mode:results[mode]for mode in MODES}
    finally:
        for channel in channels.values():channel.close()
        for process in processes.values():
            if process.pid is not None:_stop(process)
