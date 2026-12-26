"""
Module for converting WAV audio to the Furby A1800 format
and uploading via BLE using PyFluff.

Based on the ctxis/Furby project (https://github.com/ctxis/Furby)
"""
import os
import struct
import tempfile
from pathlib import Path
from typing import Optional

# A18 format header
A18_HEADER = b"\x00\xff\x00\xffGENERALPLUS SP\x00\x00"


def is_a18_file(file_path: str) -> bool:
    """Checks whether a file is a valid A18 file"""
    try:
        with open(file_path, 'rb') as f:
            header = f.read(len(A18_HEADER))
            return header == A18_HEADER
    except:
        return False


def create_a18_from_wav(wav_path: str, output_path: Optional[str] = None) -> str:
    """
    Converts a WAV file to A18 format.
    
    NOTE: This is a simplified implementation based on the A18 format.
    For full, Furby-compatible conversion you would need to use the
    a1800.dll Windows DLL (from the ctxis/Furby project) or a dedicated
    library that implements the A1800 codec.
    
    This function creates a basic A18 file that may work in some
    cases, but may not be fully compatible with the Furby Connect.
    
    For full conversion, recommended:
    1. Use the ctxis/Furby project on Windows with a1800.dll:
       https://github.com/ctxis/Furby
    2. Convert WAV → A18 using external tools
    3. Use already-converted A18 files from original DLCs
    
    Args:
        wav_path: Path to the WAV file
        output_path: Output path (optional, creates a temp file if None)
    
    Returns:
        Path of the created A18 file
    
    Raises:
        RuntimeError: If conversion fails
    """
    if output_path is None:
        with tempfile.NamedTemporaryFile(suffix=".a18", delete=False) as tmp:
            output_path = tmp.name
    
    # Read the WAV file
    try:
        import wave
        with wave.open(wav_path, 'rb') as wav_file:
            frames = wav_file.getnframes()
            sample_rate = wav_file.getframerate()
            channels = wav_file.getnchannels()
            sample_width = wav_file.getsampwidth()
            audio_data = wav_file.readframes(frames)
            
            # Basic validations
            if sample_rate not in [8000, 16000, 16001]:  # Common Furby rates
                raise RuntimeError(
                    f"Sample rate {sample_rate} not supported. "
                    "Use 8000, 16000 or 16001 Hz."
                )
            if channels != 1:
                raise RuntimeError(
                    f"Channels {channels} not supported. Use mono (1 channel)."
                )
            if sample_width != 2:  # 16-bit
                raise RuntimeError(
                    f"Sample width {sample_width} not supported. Use 16-bit (2 bytes)."
                )
    except wave.Error as e:
        raise RuntimeError(f"Error reading WAV file: {e}")
    except Exception as e:
        raise RuntimeError(f"Error processing WAV file: {e}")
    
    # Create the A18 file with header
    try:
        with open(output_path, 'wb') as a18_file:
            # Write the A18 header
            a18_file.write(A18_HEADER)
            
            # Write basic metadata (simplified format based on analysis of real A18s)
            # Note: the real format may have more fields and a different structure
            a18_file.write(struct.pack('<I', sample_rate))  # Sample rate (little-endian)
            a18_file.write(struct.pack('<H', 1))  # Channels (always 1 for mono)
            a18_file.write(struct.pack('<H', sample_width))  # Sample width
            
            # Write data size
            a18_file.write(struct.pack('<I', len(audio_data)))
            
            # Write audio data
            a18_file.write(audio_data)
    except Exception as e:
        raise RuntimeError(f"Error writing A18 file: {e}")
    
    return output_path


def convert_wav_to_a18(wav_path: str, output_path: Optional[str] = None) -> str:
    """
    Converts WAV to A18. Tries multiple approaches.
    
    Args:
        wav_path: Path to the WAV file
        output_path: Output path (optional)
    
    Returns:
        Path of the A18 file
    """
    # If it is already A18, return the path itself
    if is_a18_file(wav_path):
        return wav_path
    
    # Try basic conversion
    return create_a18_from_wav(wav_path, output_path)
