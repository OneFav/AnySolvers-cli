"""Short CLI errors with a private traceback for diagnostics."""
from pathlib import Path
import tempfile
import traceback



def error_message(exc, *, run_id=None, session_id=None):
    # ValidationError.__str__ includes the entire schema and input document.
    message = getattr(exc, 'message', None) or str(exc) or type(exc).__name__
    location = getattr(exc, 'json_path', None)
    summary = ' '.join(message.splitlines()[:1]).strip()[:240]
    if location:
        summary = f'{location}: {summary}'
    try:
        folder = None
        if run_id:
            from anysolvers.core import common
            run = common.run_path(run_id)
            if run.is_dir():
                name = 'diagnostics'
                if session_id:
                    name += '/' + common.identifier(session_id)
                folder = common.contained(run, name)
                folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', prefix='anysolvers-error-',
                                         suffix='.log', dir=folder, delete=False) as output:
            traceback.print_exception(type(exc), exc, exc.__traceback__, file=output)
            path = Path(output.name)
        return f'{summary} (details: {path})'
    except (OSError, ValueError):
        return summary
