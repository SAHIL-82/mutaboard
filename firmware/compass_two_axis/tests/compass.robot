*** Comments ***
Weak tests, on purpose: they check the first heading but never turn the compass.
MutaBoard replaces ${MUTABOARD_BOARD} to run them on changed hardware.
"content=" is needed because Renode reads any other "NAME=" as an argument name.

*** Variables ***
${MUTABOARD_BOARD}    ${CURDIR}/board.resc

*** Test Cases ***
A Heading Is Printed
    Execute Command           include "${MUTABOARD_BOARD}"
    Execute Command           sysbus.i2c1.hmc5883l HeadingDeg 45
    Create Terminal Tester    sysbus.usart2    timeout=2    defaultPauseEmulation=true
    Wait For Line On Uart     content=HEADING=4[45]\\.\\d    treatAsRegex=true
