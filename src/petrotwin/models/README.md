# Forecast models

Keep SARIMAX (the sole active forecasting algorithm in PetroTwin V2) and naive persistence statistical benchmark implementations separate. Use a shared fit/predict interface where practical, make randomness/configuration explicit, and persist model metadata with artifacts stored outside Git.
