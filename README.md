# Magic-Wand:

Copyright: Landon, Nikolas, Andrew

Handwriting-recognition pen built on the Arduino Nano 33 IoT: write uppercase letters and have them recognized and sent to another device.

# What scripts are important:

1) prediction.py: Interface with the Arduino and obtain pen gyroscopic data from the user for an initial model
2) model.py
3) Ghostbusters.py: Create an interactive game that utilizes the pen and model
4) finetune_mypen.py: Update the model with the specifics of the user’s handwriting to recognize it
5) word_write.py: Another Display interface
6) upload_to_arduino.ino: Create a folder of the same name in the directory and place this file in there, then upload the file to the Arduino for data acquisition.

# What is the importance of this topic:

1) Could this be used in learning programs such as youth development or rehabilitation (a fun way to learn to write)?
2) Could this be implemented in VR drawing? If you could predict a letter, then you could predict a word, then numbers, then objects?
   
# Steps to train model:
1) Delete mypen_dat.npz
2) Change the CKPT variable in prediction.py to "onhw_upper_acc2_gyro.pt"
3) Run prediction.py, pressing SPACE to record a letter and SPACE again to stop recording. SHIFT + Letter to change the target letter to fine-tune. Press k to save the recorded data as mypen_dat.npz. Press backspace to delete attempts in case of failure. 
4) Run finetune_mypen.py
5) Change the CKPT variable in prediction.py to "onhw_upper_acc2_gyro_ft.pt"
6) Run word_write to test how the pen does. If necessary, repeat steps 2-5 until accurate.
7) Run Ghostbusters.py and play the game!

Link to our slides containing context and additional resources: https://docs.google.com/presentation/d/1NfyfnHVS73Xmm6Z-ijimo9Hr4jeR6w5EZAkFfeqpm_Q/edit?usp=sharing

Bonus Content! https://drive.google.com/drive/u/0/folders/12rX-ztXqr5YRxLd5bYJFOoNy79YuFlYa

Thanks to onHW for the character library 
https://www.iis.fraunhofer.de/de/ff/lv/dataanalytics/anwproj/schreibtrainer/onhw-dataset.html


