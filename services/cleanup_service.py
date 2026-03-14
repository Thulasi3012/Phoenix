import sys
sys.path.append(sys.path[0] + '/..')

from models.constants.file_types import FileTypesEnum
from models.constants.file_status import FileStatusEnum, TRXFileStatusEnum
from log.logger import getAppLogger
from config.config import AppConfig
from services.file_service import FileService
from services.db_service import DbService, get_celery_db_session
import sys
sys.path.append(sys.path[0] + '/..')


app_config = AppConfig.get_config()
log = getAppLogger()


class CleanupService:

    @classmethod
    def do_cleanup(self):
        input_files_status = [FileStatusEnum.Transcription_Downloaded_By_Customer.value,
                              FileStatusEnum.Rejected.value,
                              FileStatusEnum.Error.value
                              ]
        output_files_status = [FileStatusEnum.Transcription_Downloaded_By_Customer.value,
                               FileStatusEnum.Rejected.value,
                               FileStatusEnum.Error.value,
                               FileStatusEnum.Deleted.value
                               ]
        trx_files_status = [TRXFileStatusEnum.Rejected.value,
                            TRXFileStatusEnum.Error.value,
                            TRXFileStatusEnum.Ready_For_Cleanup.value,
                            ]
        CleanupService.cleanup(int(app_config.input_files_hours_to_keep),
                               input_files_status, FileTypesEnum.input_file.value)
        CleanupService.cleanup(int(app_config.output_files_hours_to_keep),
                               output_files_status, FileTypesEnum.output_file.value)
        CleanupService.cleanup(int(app_config.input_files_hours_to_keep),
                               trx_files_status, FileTypesEnum.trx_file.value)

    @classmethod
    def cleanup(self, max_hours, status_list, files_type):
        try:
            log.info(f'Cleanup service started for files of a type {files_type}')
            session = get_celery_db_session()
            entries_to_delete = DbService.get_entries_for_deletion(session, max_hours, status_list, files_type)
            if not entries_to_delete:
                log.info('No entries for deletion')
                return
            entries_to_delete = FileService.delete_old_files(entries_to_delete, files_type)
            entries_to_delete = [item[0] for item in entries_to_delete if item[len(item)-1]]
            DbService.update_entry_as_deleted(session, entries_to_delete, files_type)
            log.info(f'Cleanup service successfully finished for files of a type {files_type}')

        except Exception as e:
            log.error(f'Error when cleaning up files. {str(e)}')
        finally:
            session.close()


def main():
    cln = CleanupService.do_cleanup()


if __name__ == "__main__":
    main()
