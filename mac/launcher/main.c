/* Watt — исполняемый файл бандла Watt.app (та же обёртка, что у Mint.app).
 *
 * Зачем C, а не shell-скрипт с `exec python3.12`: на Mac OS X 10.6 LaunchServices определяет
 * «какое это приложение» по исполняемому файлу процесса. Если это скрипт, который exec'ает
 * python, процессом становится Python.app из MacPorts — в Dock появляется ракета Python,
 * а наш LSUIElement из Info.plist никого не интересует. Способов сменить бандл у живого
 * процесса на 10.6 нет (TransformProcessType в UIElement появился в 10.7,
 * setActivationPolicy: до 10.9 работает ненадёжно).
 *
 * Поэтому исполняемый файл — вот эта программа: она встраивает интерпретатор из libpython3.12
 * и запускает Resources/main.py внутри себя. Процесс называется Watt, бандл — Watt.app,
 * иконки в Dock нет, в мониторинге системы — «Watt».
 *
 * Собирается на маке в mac/install.sh:
 *   clang main.c -o Mint $(python3.12-config --cflags --embed) $(python3.12-config --ldflags --embed)
 */
#include <Python.h>
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PY_HOME "/opt/local/Library/Frameworks/Python.framework/Versions/3.12"

int main(int argc, char **argv)
{
    /* Путь к самому себе -> Contents/MacOS/Mint -> Contents/Resources/main.py */
    char exe[PATH_MAX];
    uint32_t size = sizeof(exe);
    if (_NSGetExecutablePath(exe, &size) != 0) {
        fprintf(stderr, "Watt: не могу узнать свой путь\n");
        return 1;
    }
    char real[PATH_MAX];
    if (!realpath(exe, real)) strcpy(real, exe);
    char script[PATH_MAX];
    snprintf(script, sizeof(script), "%s/../Resources/main.py", dirname(real));

    /* Окружение, которое раньше задавал shell-обёрткой */
    setenv("PYTHONIOENCODING", "utf-8", 1);
    setenv("LANG", "ru_RU.UTF-8", 0);
    setenv("PATH", "/opt/local/bin:/opt/local/sbin:/usr/bin:/bin:/usr/sbin:/sbin", 1);

    PyStatus status;
    PyConfig config;
    PyConfig_InitPythonConfig(&config);
    config.isolated = 0;
    config.parse_argv = 0;
    status = PyConfig_SetBytesString(&config, &config.home, PY_HOME);
    if (PyStatus_Exception(status)) goto fail;
    /* program_name влияет на sys.executable и на поиск стандартной библиотеки */
    status = PyConfig_SetBytesString(&config, &config.program_name, PY_HOME "/bin/python3.12");
    if (PyStatus_Exception(status)) goto fail;
    status = PyConfig_SetBytesString(&config, &config.run_filename, script);
    if (PyStatus_Exception(status)) goto fail;
    status = PyConfig_SetBytesArgv(&config, argc, argv);
    if (PyStatus_Exception(status)) goto fail;

    status = Py_InitializeFromConfig(&config);
    if (PyStatus_Exception(status)) goto fail;
    PyConfig_Clear(&config);
    return Py_RunMain();

fail:
    PyConfig_Clear(&config);
    if (PyStatus_IsExit(status)) return status.exitcode;
    Py_ExitStatusException(status);   /* печатает причину и завершает */
    return 1;
}
