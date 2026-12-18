"""
DeepFilterNet 0.5.6과 torchaudio 2.9+ 호환

df.io가 `from torchaudio.backend.common import AudioMetaData`를 하는데, torchaudio 2.9에서
torchaudio.backend가 없어졌다. AudioMetaData는 df.io.load_audio의 반환 타입 표시에만 쓰이고
VoxTrace는 load_audio를 쓰지 않으므로 (오디오는 librosa로 읽음) 빈 자리 모듈을 넣어 import만 통과시킨다.
torchaudio에 그 모듈이 있으면 아무것도 하지 않는다.
"""

import sys
import types


def install() -> None:
    try:
        import torchaudio.backend.common  # noqa: F401
        return
    except ImportError:
        pass

    class AudioMetaData:  # 타입 표시용 자리 (실제로 만들어지지 않음)
        pass

    backend = sys.modules.get("torchaudio.backend") or types.ModuleType("torchaudio.backend")
    common = types.ModuleType("torchaudio.backend.common")
    common.AudioMetaData = AudioMetaData
    backend.common = common
    sys.modules["torchaudio.backend"] = backend
    sys.modules["torchaudio.backend.common"] = common
