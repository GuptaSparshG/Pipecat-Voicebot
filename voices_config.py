from typing import List, Dict

VOICE_MODELS: Dict[str, List[str]] = {
    "azure_realtime": [
        "en-IN-Meera:DragonHDLatestNeural1",
        "en-IN-Aarti:DragonHDLatestNeural1",
        "en-IN-Arjun:DragonHDLatestNeural1",
        "en-IN-AartiIndicNeural",
        "en-IN-ArjunIndicNeural",
        "en-IN-NeerjaIndicNeural",
        "en-IN-PrabhatIndicNeural",
        "en-IN-AaravNeural",
        "en-IN-AashiNeural",
        "en-IN-AartiNeural",
        "en-IN-ArjunNeural",
        "en-IN-AnanyaNeural",
        "en-IN-KavyaNeural",
        "en-IN-KunalNeural",
        "en-IN-NeerjaNeural",
        "en-IN-PrabhatNeural",
        "en-IN-RehaanNeural",
    ],
    "openai": [],
}

def get_voices(model_name: str) -> List[str]:
    """
    Example:
        get_voices("azure_realtime")
    """
    if model_name not in VOICE_MODELS:
        raise ValueError(f"Model '{model_name}' not found in voice configuration.")

    return VOICE_MODELS[model_name]

def get_available_models() -> List[str]:
    """
    Returns all available model names.
    """
    return list(VOICE_MODELS.keys())