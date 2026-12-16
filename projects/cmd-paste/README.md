# CMD Paste · построчная вставка в консоль

Win32-утилита на C для классического окна CMD. По F8 она читает буфер обмена, вставляет одну строку и оставляет пользователю возможность проверить её перед нажатием Enter. Ctrl+Alt+Q завершает работу.

[Программа](cmd-paste.c) · [Проверка логики](test-logic.c) · [Сборка](build.sh) · [Лицензия MIT](LICENSE.txt)

## Проверка на Linux

```bash
cc -std=c11 -O1 -ffreestanding -fno-builtin -fshort-wchar '-D__declspec(x)=' -D__stdcall= -ffunction-sections -fdata-sections -Wl,--gc-sections test-logic.c -o /tmp/cmd-paste-test
/tmp/cmd-paste-test
```

Тест подменяет функции Win32 и выполняет 13 проверок логики. Для сборки под Windows используйте `bash build.sh` с Clang, LLD и llvm-objdump. Интерактивная вставка в настоящем CMD требует отдельной проверки на Windows.

[К списку проектов](../../README.md)
