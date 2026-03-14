from enum import Enum


class FileStatusEnum(Enum):
    Record_Created = 1
    Accepted = 2
    Audio_Uploaded = 3
    Transcription_In_Progress = 4
    Transcription_Completed = 5
    Transcription_Downloaded_By_Customer = 6
    Rejected = 7
    Storage_Failure = 8
    Error = 9
    Conversion_In_Progress = 10
    Deleted = 99
    Sgmca_Audio_Created = 42
    ASR_Queued      = "ASR_Queued"       # Job published to asr-inference-queue
    ASR_Processing  = "ASR_Processing"   # ASR worker picked up the job
    ASR_Completed   = "ASR_Completed"    # ASR worker finished processing

# ## Status Flow After This Change
# ```
# Audio_Uploaded          ← file submitted via /submit
#       ↓
# Transcription_In_Progress  ← Celery worker picked up task
#       ↓
# ASR_Queued              ← job published to asr-inference-queue  ✅ NEW
#       ↓
# ASR_Processing          ← ASR worker picked up job (Part 2)
#       ↓
# ASR_Completed           ← ASR worker finished (Part 2)
#       ↓
# Transcription_Completed ← final status


class TRXFileStatusEnum(Enum):      # trying to reuse FileStatusEnum codes to keep things consistent for users
    Record_Created = 1
    Accepted = 2
    Audio_Uploaded = 3          # Uploaded_To_Azure
    Rejected = 7
    Storage_Failure = 8    # Azure_Upload_Failure
    Error = 9
    Conversion_In_Progress = 10
    File_Submitted = 11
    File_Submission_Failure = 12
    Status_Request_Failure = 13
    File_Info_Request_Failure = 14
    File_Conversion_Failure = 15
    File_Conversion_Success = 16
    File_Conversion_Partial_Success = 17
    # NOTE: Download status cannot be added to the db until the downloaded file is added to the db and receives a file id.
    # A file won't be added to the db if it wasn't downloaded for any reason
    Converted_File_Ready_For_Download = 18
    Converted_Output_File_Download_Success = 19
    Ready_For_Cleanup = 20
    SAS_Token_Create_Failure = 21
    File_Conversion_In_Progress = 23
    Transcription_In_Progress = 24
    Transcription_Completed = 25
    Deleted = 99
