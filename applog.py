"""App logging: a rotating file in logs/, plus hooks so no error goes unseen (pythonw has no console)."""
import logging
import logging.handlers
import os
import sys
import threading

# Frozen exe: __file__ is a temp unpack dir that is deleted on exit, and the exe's own folder may be
# read-only, so logs go to %LOCALAPPDATA%. From source: logs/ beside the code.
LOG_DIR = (os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'EQ Log Parser', 'logs')
           if getattr(sys, 'frozen', False) else os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs'))
LOG_FILE = os.path.join(LOG_DIR, 'app.log')
log = logging.getLogger('eqparser')


class _ErrorCounter(logging.Handler):
    """Counts ERROR+ records so the UI can show that something went wrong."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.count = 0

    def emit(self, record):
        self.count += 1


errors = _ErrorCounter()


def setup(level='INFO'):
    os.makedirs(LOG_DIR, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    fh = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding='utf-8')
    fh.setFormatter(logging.Formatter('%(asctime)s %(levelname)-8s [%(threadName)s] %(name)s: %(message)s'))
    root.addHandler(fh)
    root.addHandler(errors)
    if sys.stderr:   # None under pythonw
        root.addHandler(logging.StreamHandler())
    logging.captureWarnings(True)
    sys.excepthook = lambda t, v, tb: log.critical('Uncaught exception', exc_info=(t, v, tb))
    threading.excepthook = lambda a: log.critical(
        'Uncaught exception in thread %s', a.thread.name if a.thread else '?',
        exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


def hook_tk(root):
    """Tk swallows callback errors into stderr (invisible under pythonw); send them to the log."""
    root.report_callback_exception = lambda t, v, tb: log.error('Error in UI callback', exc_info=(t, v, tb))
