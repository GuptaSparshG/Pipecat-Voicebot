# """
# Audio upload utility for S3 multipart uploads.
# Handles both short recordings (standalone upload) and long recordings (multipart upload).
# Supports merged audio only (user + bot combined).
# """

# import asyncio
# import io
# import os
# import struct
# import wave
# from typing import Optional

# import boto3
# from loguru import logger


# class AudioUploader:
#     """Manages audio uploads to S3 — routes between standalone and multipart."""

#     def __init__(self, conversation_id: str, audio_buffer_size: int, s3_key_prefix: str):
#         """
#         Args:
#             conversation_id: UUID of the conversation; used for audio filename.
#             audio_buffer_size: Size of the audio buffer chunks (matches S3 min part size).
#             s3_key_prefix: S3 key prefix in bucket (e.g. "conversations").
#         """
#         self._conversation_id = conversation_id
#         self._audio_buffer_size = audio_buffer_size
#         self._bucket_name = os.getenv("AWS_BUCKET_NAME")

#         # S3 key: {prefix}/{conversation_id}/{conversation_id}.wav
#         self._s3_object_key = f"{s3_key_prefix}/{self._conversation_id}/{self._conversation_id}.wav"

#         self._multipart_upload_started = False

#         self._s3_uploader = S3MultipartUploader(self._bucket_name, self._s3_object_key)

#     async def upload_audio_wav_to_s3(
#         self, audio: bytes, sample_rate: int, num_channels: int
#     ):
#         """
#         Determines whether the audio buffer should be uploaded as a standalone file
#         or as part of a multipart upload.
#         """
#         try:
#             if len(audio) < self._audio_buffer_size and not self._multipart_upload_started:
#                 # Short recording — standalone upload
#                 logger.info("Uploading standalone .wav file to S3")
#                 with io.BytesIO() as buffer:
#                     with wave.open(buffer, "wb") as wf:
#                         wf.setsampwidth(2)
#                         wf.setnchannels(num_channels)
#                         wf.setframerate(sample_rate)
#                         wf.writeframes(audio)

#                     try:
#                         self._s3_uploader.upload_standalone_audio(
#                             self._s3_object_key, buffer.getvalue()
#                         )
#                     except Exception as e:
#                         logger.error(f"Error uploading standalone audio: {e}")
#             else:
#                 # Long recording — multipart upload
#                 logger.info("Uploading multipart chunk to S3")
#                 self._multipart_upload_started = True

#                 try:
#                     await self._s3_uploader.upload_multipart_audio(
#                         audio, sample_rate, num_channels
#                     )
#                 except Exception as e:
#                     logger.error(f"Error uploading multipart audio: {e}")

#         except Exception as e:
#             logger.error(f"upload_audio_wav_to_s3 error: {e}")

#     async def finalize_upload(self):
#         """Complete the multipart upload with correct WAV header."""
#         if self._multipart_upload_started:
#             logger.info("Finalizing multipart upload")
#             await self._s3_uploader.finalize_multipart_upload()
#         else:
#             logger.debug("No multipart upload to finalize")


# class S3MultipartUploader:
#     """Manages S3 multipart uploads with WAV header correction."""

#     def __init__(self, bucket_name: str, key: str, bits_per_sample: int = 16):
#         self._bucket_name = bucket_name
#         self._s3_client = self._get_s3_client()
#         self.key = key
#         self.sample_rate = None
#         self.num_channels = None
#         self.bits_per_sample = bits_per_sample

#         self.upload_id: Optional[str] = None
#         self.parts = []
#         self.part_number = 1
#         self.total_audio_bytes = 0

#         # WAV format calculations
#         self.bytes_per_sample = self.bits_per_sample // 8
#         self.block_align = None
#         self.byte_rate = None

#         self._first_chunk_audio_bytes = bytearray()

#         self._saved_latest_audio_chunk_complete = asyncio.Event()
#         self._saved_latest_audio_chunk_complete.set()

#     def _get_s3_client(self):
#         """Create S3 client via STS AssumeRole."""
#         sts = boto3.client("sts")
#         assumed = sts.assume_role(
#             RoleArn=os.getenv("AWS_ROLE_ARN"),
#             RoleSessionName="pipecat-upload-audio-session",
#             DurationSeconds=3600,
#         )
#         creds = assumed["Credentials"]
#         return boto3.client(
#             "s3",
#             aws_access_key_id=creds["AccessKeyId"],
#             aws_secret_access_key=creds["SecretAccessKey"],
#             aws_session_token=creds["SessionToken"],
#         )

#     def _get_s3_client(self):
#         """Create S3 client using IAM credentials from environment."""
#         return boto3.client(
#             "s3",
#             aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
#             aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
#             region_name=os.getenv("AWS_DEFAULT_REGION", "ap-south-1"),
#             )

#     def _create_wav_header(self, data_size: int, sample_rate: int, num_channels: int) -> bytes:
#         """Create WAV file header with known data size."""
#         self.block_align = num_channels * self.bytes_per_sample
#         self.byte_rate = sample_rate * self.block_align
#         file_size = 36 + data_size  # 44 byte header - 8 bytes for RIFF chunk

#         header = io.BytesIO()
#         header.write(b"RIFF")
#         header.write(struct.pack("<I", file_size))
#         header.write(b"WAVE")
#         header.write(b"fmt ")
#         header.write(struct.pack("<I", 16))       # PCM format chunk size
#         header.write(struct.pack("<H", 1))         # PCM format
#         header.write(struct.pack("<H", num_channels))
#         header.write(struct.pack("<I", sample_rate))
#         header.write(struct.pack("<I", self.byte_rate))
#         header.write(struct.pack("<H", self.block_align))
#         header.write(struct.pack("<H", self.bits_per_sample))
#         header.write(b"data")
#         header.write(struct.pack("<I", data_size))
#         return header.getvalue()

#     def upload_standalone_audio(self, s3_object_key: str, body: bytes):
#         """Upload a single standalone audio file to S3 via put_object."""
#         standalone_s3_client = self._get_s3_client()
#         standalone_s3_client.put_object(
#             Bucket=self._bucket_name, Key=s3_object_key, Body=body
#         )
#         logger.info(
#             f"Standalone upload complete: s3://{self._bucket_name}/{s3_object_key}"
#         )
#         standalone_s3_client.close()

#     async def start_multipart_upload(self, sample_rate: int, num_channels: int):
#         """Initialize a multipart upload and return a placeholder WAV header."""
#         self.sample_rate = sample_rate
#         self.num_channels = num_channels

#         response = await asyncio.to_thread(
#             self._s3_client.create_multipart_upload,
#             Bucket=self._bucket_name,
#             Key=self.key,
#             ContentType="audio/wav",
#         )
#         self.upload_id = response["UploadId"]
#         logger.info(f"Multipart upload started: upload_id={self.upload_id}")

#         placeholder_header = self._create_wav_header(0, sample_rate, num_channels)
#         return placeholder_header

#     async def upload_multipart_audio(self, audio: bytes, sample_rate: int, num_channels: int):
#         """Upload an audio chunk as a multipart part."""
#         self._saved_latest_audio_chunk_complete.clear()

#         body = audio
#         if not self.upload_id:
#             header = await self.start_multipart_upload(sample_rate, num_channels)
#             body = header + audio
#             self._first_chunk_audio_bytes = audio

#         response = await asyncio.to_thread(
#             self._s3_client.upload_part,
#             Bucket=self._bucket_name,
#             Key=self.key,
#             PartNumber=self.part_number,
#             UploadId=self.upload_id,
#             Body=body,
#         )

#         self.parts.append({"ETag": response["ETag"], "PartNumber": self.part_number})
#         self.part_number += 1
#         self.total_audio_bytes += len(audio)

#         logger.debug(
#             f"Uploaded part {self.part_number - 1}, "
#             f"total_audio_bytes={self.total_audio_bytes}"
#         )

#         self._saved_latest_audio_chunk_complete.set()

#     async def finalize_multipart_upload(self):
#         """Complete the multipart upload with corrected WAV header."""
#         if not self.upload_id:
#             logger.debug("No multipart upload in progress")
#             return

#         # Wait for last chunk to finish uploading
#         await self._saved_latest_audio_chunk_complete.wait()

#         # Create correct header with final audio data size
#         correct_header = self._create_wav_header(
#             self.total_audio_bytes, self.sample_rate, self.num_channels
#         )

#         # Re-upload Part 1 with correct header + original first chunk audio
#         response = self._s3_client.upload_part(
#             Bucket=self._bucket_name,
#             Key=self.key,
#             PartNumber=1,
#             UploadId=self.upload_id,
#             Body=correct_header + self._first_chunk_audio_bytes,
#         )
#         self.parts[0]["ETag"] = response["ETag"]

#         # Complete multipart upload
#         self._s3_client.complete_multipart_upload(
#             Bucket=self._bucket_name,
#             Key=self.key,
#             UploadId=self.upload_id,
#             MultipartUpload={"Parts": self.parts},
#         )
#         logger.info(
#             f"Multipart upload complete: s3://{self._bucket_name}/{self.key}"
#         )
#         self._s3_client.close()

#     def abort_upload(self, upload_id: Optional[str] = None):
#         """Cancel the multipart upload."""
#         uid = upload_id or self.upload_id
#         if uid:
#             self._s3_client.abort_multipart_upload(
#                 Bucket=self._bucket_name, Key=self.key, UploadId=uid
#             )
#             self.upload_id = None
#             self.parts = []
#             logger.info(f"Multipart upload aborted: {uid}")




#################################
###### This below we are using facing jitter issue because of buffer management ########

# """
# Audio upload utility for S3 multipart uploads.
# Handles both short recordings (standalone upload) and long recordings (multipart upload).
# Supports merged audio only (user + bot combined).
# """

# import asyncio
# import io
# import os
# import struct
# import wave
# from typing import Optional

# import boto3
# from loguru import logger


# class AudioUploader:
#     """Manages audio uploads to S3 — routes between standalone and multipart."""

#     def __init__(self, conversation_id: str, audio_buffer_size: int, s3_key_prefix: str):
#         """
#         Args:
#             conversation_id: UUID of the conversation; used for audio filename.
#             audio_buffer_size: Size of the audio buffer chunks (matches S3 min part size).
#             s3_key_prefix: S3 key prefix in bucket (e.g. "conversations").
#         """
#         self._conversation_id = conversation_id
#         self._audio_buffer_size = audio_buffer_size
#         self._bucket_name = os.getenv("AWS_BUCKET_NAME")

#         # S3 key: {prefix}/{conversation_id}.wav
#         self._s3_object_key = f"{s3_key_prefix}/{self._conversation_id}.wav"

#         self._multipart_upload_started = False

#         self._s3_uploader = S3MultipartUploader(self._bucket_name, self._s3_object_key)

#     async def upload_audio_wav_to_s3(
#         self, audio: bytes, sample_rate: int, num_channels: int
#     ):
#         """
#         Determines whether the audio buffer should be uploaded as a standalone file
#         or as part of a multipart upload.
#         """
#         try:
#             if len(audio) < self._audio_buffer_size and not self._multipart_upload_started:
#                 # Short recording — standalone upload
#                 logger.info("Uploading standalone .wav file to S3")
#                 with io.BytesIO() as buffer:
#                     with wave.open(buffer, "wb") as wf:
#                         wf.setsampwidth(2)
#                         wf.setnchannels(num_channels)
#                         wf.setframerate(sample_rate)
#                         wf.writeframes(audio)

#                     try:
#                         self._s3_uploader.upload_standalone_audio(
#                             self._s3_object_key, buffer.getvalue()
#                         )
#                     except Exception as e:
#                         logger.error(f"Error uploading standalone audio: {e}")
#             else:
#                 # Long recording — multipart upload
#                 logger.info("Uploading multipart chunk to S3")
#                 self._multipart_upload_started = True

#                 try:
#                     await self._s3_uploader.upload_multipart_audio(
#                         audio, sample_rate, num_channels
#                     )
#                 except Exception as e:
#                     logger.error(f"Error uploading multipart audio: {e}")

#         except Exception as e:
#             logger.error(f"upload_audio_wav_to_s3 error: {e}")

#     async def finalize_upload(self):
#         """Complete the multipart upload with correct WAV header."""
#         if self._multipart_upload_started:
#             logger.info("Finalizing multipart upload")
#             await self._s3_uploader.finalize_multipart_upload()
#         else:
#             logger.debug("No multipart upload to finalize")


# class S3MultipartUploader:
#     """Manages S3 multipart uploads with WAV header correction."""

#     def __init__(self, bucket_name: str, key: str, bits_per_sample: int = 16):
#         self._bucket_name = bucket_name
#         self._s3_client = self._get_s3_client()
#         self.key = key
#         self.sample_rate = None
#         self.num_channels = None
#         self.bits_per_sample = bits_per_sample

#         self.upload_id: Optional[str] = None
#         self.parts = []
#         self.part_number = 1
#         self.total_audio_bytes = 0

#         # WAV format calculations
#         self.bytes_per_sample = self.bits_per_sample // 8
#         self.block_align = None
#         self.byte_rate = None

#         self._first_chunk_audio_bytes = bytearray()

#         self._saved_latest_audio_chunk_complete = asyncio.Event()
#         self._saved_latest_audio_chunk_complete.set()

#     def _get_s3_client(self):
#         """Create S3 client using IAM credentials from environment."""
#         return boto3.client(
#             "s3",
#             aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
#             aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
#             region_name=os.getenv("AWS_DEFAULT_REGION", "ap-south-1"),
#         )

#     def _create_wav_header(self, data_size: int, sample_rate: int, num_channels: int) -> bytes:
#         """Create WAV file header with known data size."""
#         self.block_align = num_channels * self.bytes_per_sample
#         self.byte_rate = sample_rate * self.block_align
#         file_size = 36 + data_size  # 44 byte header - 8 bytes for RIFF chunk

#         header = io.BytesIO()
#         header.write(b"RIFF")
#         header.write(struct.pack("<I", file_size))
#         header.write(b"WAVE")
#         header.write(b"fmt ")
#         header.write(struct.pack("<I", 16))       # PCM format chunk size
#         header.write(struct.pack("<H", 1))         # PCM format
#         header.write(struct.pack("<H", num_channels))
#         header.write(struct.pack("<I", sample_rate))
#         header.write(struct.pack("<I", self.byte_rate))
#         header.write(struct.pack("<H", self.block_align))
#         header.write(struct.pack("<H", self.bits_per_sample))
#         header.write(b"data")
#         header.write(struct.pack("<I", data_size))
#         return header.getvalue()

#     def upload_standalone_audio(self, s3_object_key: str, body: bytes):
#         """Upload a single standalone audio file to S3 via put_object."""
#         standalone_s3_client = self._get_s3_client()
#         standalone_s3_client.put_object(
#             Bucket=self._bucket_name, Key=s3_object_key, Body=body
#         )
#         logger.info(
#             f"Standalone upload complete: s3://{self._bucket_name}/{s3_object_key}"
#         )
#         standalone_s3_client.close()

#     async def start_multipart_upload(self, sample_rate: int, num_channels: int):
#         """Initialize a multipart upload and return a placeholder WAV header."""
#         self.sample_rate = sample_rate
#         self.num_channels = num_channels

#         response = await asyncio.to_thread(
#             self._s3_client.create_multipart_upload,
#             Bucket=self._bucket_name,
#             Key=self.key,
#             ContentType="audio/wav",
#         )
#         self.upload_id = response["UploadId"]
#         logger.info(f"Multipart upload started: upload_id={self.upload_id}")

#         placeholder_header = self._create_wav_header(0, sample_rate, num_channels)
#         return placeholder_header

#     async def upload_multipart_audio(self, audio: bytes, sample_rate: int, num_channels: int):
#         """Upload an audio chunk as a multipart part."""
#         self._saved_latest_audio_chunk_complete.clear()

#         body = audio
#         if not self.upload_id:
#             header = await self.start_multipart_upload(sample_rate, num_channels)
#             body = header + audio
#             self._first_chunk_audio_bytes = audio

#         response = await asyncio.to_thread(
#             self._s3_client.upload_part,
#             Bucket=self._bucket_name,
#             Key=self.key,
#             PartNumber=self.part_number,
#             UploadId=self.upload_id,
#             Body=body,
#         )

#         self.parts.append({"ETag": response["ETag"], "PartNumber": self.part_number})
#         self.part_number += 1
#         self.total_audio_bytes += len(audio)

#         logger.debug(
#             f"Uploaded part {self.part_number - 1}, "
#             f"total_audio_bytes={self.total_audio_bytes}"
#         )

#         self._saved_latest_audio_chunk_complete.set()

#     async def finalize_multipart_upload(self):
#         """Complete the multipart upload with corrected WAV header."""
#         if not self.upload_id:
#             logger.debug("No multipart upload in progress")
#             return

#         # Wait for last chunk to finish uploading
#         await self._saved_latest_audio_chunk_complete.wait()

#         # Create correct header with final audio data size
#         correct_header = self._create_wav_header(
#             self.total_audio_bytes, self.sample_rate, self.num_channels
#         )

#         # Re-upload Part 1 with correct header + original first chunk audio
#         response = self._s3_client.upload_part(
#             Bucket=self._bucket_name,
#             Key=self.key,
#             PartNumber=1,
#             UploadId=self.upload_id,
#             Body=correct_header + self._first_chunk_audio_bytes,
#         )
#         self.parts[0]["ETag"] = response["ETag"]

#         # Complete multipart upload
#         self._s3_client.complete_multipart_upload(
#             Bucket=self._bucket_name,
#             Key=self.key,
#             UploadId=self.upload_id,
#             MultipartUpload={"Parts": self.parts},
#         )
#         logger.info(
#             f"Multipart upload complete: s3://{self._bucket_name}/{self.key}"
#         )
#         self._s3_client.close()

#     def abort_upload(self, upload_id: Optional[str] = None):
#         """Cancel the multipart upload."""
#         uid = upload_id or self.upload_id
#         if uid:
#             self._s3_client.abort_multipart_upload(
#                 Bucket=self._bucket_name, Key=self.key, UploadId=uid
#             )
#             self.upload_id = None
#             self.parts = []
#             logger.info(f"Multipart upload aborted: {uid}")



############################
# Uploading full audio on the client Disconnected
############################
"""
Audio upload utility for S3.
Accumulates all audio in memory during the call, then uploads
a single complete WAV file when the session ends.
"""

import io
import os
import wave

import boto3
from loguru import logger


class AudioUploader:
    """Accumulates audio chunks in memory and uploads a single WAV to S3 on finalize."""

    def __init__(self, conversation_id: str, s3_key_prefix: str):
        self._conversation_id = conversation_id
        self._bucket_name = os.getenv("AWS_BUCKET_NAME")
        self._s3_object_key = f"{s3_key_prefix}/{self._conversation_id}.wav"

        # In-memory accumulator
        self._audio_bytes = bytearray()
        self._sample_rate = None
        self._num_channels = None

    def _get_s3_client(self):
        return boto3.client(
            "s3",
            aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
            aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
            region_name=os.getenv("AWS_DEFAULT_REGION", "ap-south-1"),
        )

    def accumulate(self, audio: bytes, sample_rate: int, num_channels: int):
        """Buffer audio chunk in memory. Called on every on_audio_data event."""
        if self._sample_rate is None:
            self._sample_rate = sample_rate
            self._num_channels = num_channels
        self._audio_bytes.extend(audio)

    async def finalize_upload(self):
        """Build a complete WAV file from accumulated audio and upload to S3."""
        if not self._audio_bytes:
            logger.warning("No audio data to upload — skipping")
            return

        logger.info(
            f"Uploading complete WAV to S3 — "
            f"{len(self._audio_bytes)} bytes, "
            f"sample_rate={self._sample_rate}, "
            f"channels={self._num_channels}"
        )

        try:
            audio_snapshot = bytes(self._audio_bytes)
            self._audio_bytes = bytearray()  # free main buffer immediately

            wav_buffer = io.BytesIO()
            with wave.open(wav_buffer, "wb") as wf:
                wf.setsampwidth(2)  # 16-bit
                wf.setnchannels(self._num_channels)
                wf.setframerate(self._sample_rate)
                wf.writeframes(audio_snapshot)
            del audio_snapshot  # free snapshot before S3 upload

            s3 = self._get_s3_client()
            s3.put_object(
                Bucket=self._bucket_name,
                Key=self._s3_object_key,
                Body=wav_buffer.getvalue(),
                ContentType="audio/wav",
            )
            s3.close()

            logger.info(
                f"Upload complete: s3://{self._bucket_name}/{self._s3_object_key}"
            )
        except Exception as e:
            logger.error(f"Failed to upload WAV to S3: {e}")