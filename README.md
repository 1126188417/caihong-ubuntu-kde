# HW16 caihong

Run screen.py as the desktop user. 60-second screen blanking trial only. A fixed sudo helper observes pmic_pwrkey release and gpio-keys lid events while inhibiting logind key, lid and sleep actions. Screen blanking does not lock the session. Remain with the tablet and reopen the cover before the test expires. No persistent policy changes. Tested with simulated events.