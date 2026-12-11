"""rc_paths.py -- the locations every script uses. Override them with environment variables.

  REPOCUE_HOME        holds runs/reb_pilot (trial folders, logs, gateway state) and configs/ (model keys, never committed).
                      Default: the repository root.
  REPOCUE_DATA        task tables, repository clones and every out/ folder the scripts write.
                      Default: <REPOCUE_HOME>/data.
  DEEPSWE_HOME        a checkout of the DeepSWE harness with its tasks/ folder and the Pier virtual environment.
                      Default: ~/baselines/deep-swe.
  REPOCUE_AZURE_BASE  the OpenAI-compatible endpoint of the solver model, ending in /openai/v1.
"""
import os

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOME = os.environ.get('REPOCUE_HOME') or CODE
DATA = os.environ.get('REPOCUE_DATA') or os.path.join(HOME, 'data')
DEEPSWE = os.environ.get('DEEPSWE_HOME') or os.path.expanduser('~/baselines/deep-swe')
RUNS = HOME + '/runs/reb_pilot'
CONFIGS = HOME + '/configs'
AZURE_BASE = os.environ.get('REPOCUE_AZURE_BASE') or 'https://YOUR-RESOURCE.services.ai.azure.com/openai/v1'
