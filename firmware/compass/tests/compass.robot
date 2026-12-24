*** Comments ***
The project's own tests, as a careful student would write them.
MutaBoard replaces ${MUTABOARD_BOARD} to run them on changed hardware.
"content=" is needed because Renode reads any other "NAME=" as an argument name.

*** Variables ***
${MUTABOARD_BOARD}    ${CURDIR}/board.resc

*** Test Cases ***
Heading Follows The Compass
    Execute Command           include "${MUTABOARD_BOARD}"
    Execute Command           sysbus.i2c1.hmc5883l HeadingDeg 45
    Create Terminal Tester    sysbus.usart2    timeout=2    defaultPauseEmulation=true
    Wait For Line On Uart     content=HEADING=4[45]\\.\\d    treatAsRegex=true
    Execute Command           sysbus.i2c1.hmc5883l HeadingDeg 135
    Wait For Line On Uart     content=HEADING=13[45]\\.\\d    treatAsRegex=true
