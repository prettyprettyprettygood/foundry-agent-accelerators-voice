"""Before a deployment: the assistant's final definition, now that the API and its connection exist."""

import voice_agent
from _common import env

if __name__ == "__main__":
    voice_agent.write(env())
