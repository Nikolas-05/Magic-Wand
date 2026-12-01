# Magic-Wand:

Air-writing pen built on the Arduino Nano 33 BLE Sense Rev2 (BMI270 + BMM150): write uppercase letters in the air and have them recognized and sent to another device.

# What scripts are important:

1) prediction.py
2) model.py
3) Ghostbusters.py
4) finetune_mypen.py
5) word_write.py

# What is the importance of this topic:

1) Could this be used in learning programs such as youth development or rehabilitation (a fun way to learn to write)?
2) Could this be implemented in VR drawing? If you could predict a letter, then you could predict a word, then numbers, then objects?
   
# Steps to train model:
1) Run finetune_mypen.py, pressing SPACE to record a letter and SPACE again to stop recording. SPACE + K to change target letter to fine tune.
2) Run word_write to test how the pen does. If necessary, run finetune again.


