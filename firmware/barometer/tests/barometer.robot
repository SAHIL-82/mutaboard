*** Comments ***
The project's own tests, as a careful student would write them.
MutaBoard replaces ${MUTABOARD_BOARD} to run them on changed hardware.
"content=" is needed because Renode reads any other "NAME=" as an argument name.

*** Variables ***
${MUTABOARD_BOARD}    ${CURDIR}/board.resc

*** Test Cases ***
Pressure Follows The Weather
    Execute Command           include "${MUTABOARD_BOARD}"
    Execute Command           sysbus.i2c1.bmp280 PressureHpa 990
    Create Terminal Tester    sysbus.usart2    timeout=2    defaultPauseEmulation=true
    Wait For Line On Uart     content=PRESSURE=(989|990)\\.\\d\\d    treatAsRegex=true
    Execute Command           sysbus.i2c1.bmp280 PressureHpa 1020
    Wait For Line On Uart     content=PRESSURE=(1019|1020)\\.\\d\\d    treatAsRegex=true
