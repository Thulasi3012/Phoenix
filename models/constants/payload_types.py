from enum import Enum


class PayloadTypesEnum(Enum):
    Payload_OriginalAudioPlaintextEncryptedJson = 0
    Payload_NoAudioNoPlaintextUnencryptedJson = 1
    Payload_NoAudioPlaintextEncryptedJson = 2
    Payload_AudioPlainTextWithAndWithOutDiarizationEncrypted = 17
    Payload_CaseTestify = 33
    Payload_TRX_SgmcaAudioNoPlaintextEncryptedJson = 58
    Payload_TRX_OriginalAudioPlaintextEncryptedJson = 76
    Payload_TRX_SgmcaAudioPlaintextEncryptedJson = 87
