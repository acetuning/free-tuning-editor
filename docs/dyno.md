# How the dyno estimates work

Open **Tools → Dyno** to use a local CSV log or illustrate known peak figures. The binary editor has no way to determine engine output from the number of edited bytes.

## Estimate from a log

Choose **Airflow log**, open a CSV or TSV and select engine speed in rpm and measured mass airflow in grams per second. The reader also accepts kg/h and divides it by 3.6. Mass per stroke (mg/stroke) and requested airflow use different quantities. Export the measured mass-flow rate from your logger for this calculation.

Select the data rows for one pull. For each valid sample, calculate the following values in this order.

```text
power_hp  = airflow_g_per_second / 0.8
torque_Nm = power_hp × 7121 / rpm
```

The divisor of 0.8 g/s per hp is an empirical airflow-to-power assumption. The multiplier 7121 converts mechanical horsepower and rpm to Nm. Airflow calibration, mixture, combustion efficiency and engine operating conditions affect the estimate. The model contains no drivetrain-loss correction or dynamometer calibration.

For example, 120 g/s at 3000 rpm gives 150 hp and 356.05 Nm. The chart rounds each result to a whole number *after* calculating torque, so this sample appears as 150 hp and 356 Nm. Mechanical hp and metric PS/KM use different units.

The plot skips rows with missing or non-numeric inputs and non-positive rpm. It sorts the selected samples by rpm. Peak power and peak torque are selected independently from the rounded series. A maximum shared by multiple samples is displayed at its first (lowest) rpm. The estimate uses the selected rows only. Airflow and rpm recorded during different pulls can give inconsistent curves.

Example CSV for the **Airflow log** tab:

```csv
Engine speed (rpm),Mass air flow (g/s)
2000,56
3000,120
4000,160
```

These three samples produce 70/150/200 hp and 249/356/356 Nm. The first torque maximum appears at 3000 rpm.

## Illustration from four known peaks

The **Peak illustration** tab takes stock hp, modified hp, stock Nm and modified Nm from the user. It illustrates the same curve templates used for catalog figures. The sample values in the controls are fictional. Editing a map does not supply or change any of these peaks.

Each series has eleven factors, ordered from the first to the last rpm sample.

| Series | Factors |
|---|---|
| Stock power | 0.12, 0.20, 0.32, 0.48, 0.63, 0.78, 0.88, 0.95, 1.00, 0.97, 0.92 |
| Modified power | 0.13, 0.22, 0.35, 0.52, 0.69, 0.83, 0.91, 0.97, 1.00, 0.98, 0.95 |
| Stock torque | 0.32, 0.56, 0.84, 1.00, 0.98, 0.94, 0.88, 0.82, 0.74, 0.65, 0.55 |
| Modified torque | 0.36, 0.62, 0.90, 1.00, 0.99, 0.96, 0.92, 0.87, 0.79, 0.69, 0.58 |

The x-axis starts at 1000 rpm and advances in 500 rpm steps. It includes the chosen endpoint (5000, 5750, 6000 or 6500). The default endpoint is 6000 rpm. At 5750 rpm the last step spans 250 rpm.

For a grid of N samples, sample i uses template position `10 × i / (N − 1)`. Linearly interpolate the neighboring factors at that position, multiply by the corresponding supplied peak, then round to a whole number. At an endpoint of 6000 rpm the grid has eleven samples, so every template factor is used directly. A stock peak of 200 hp gives `200 × 0.78 = 156 hp` at 3500 rpm. Other grid sizes can miss the template's exact maximum. Power and torque are independently shaped in this illustration, so the plotted points do not constitute a physically measured power/torque pair.

## Obliczenia po polsku

W zakładce **Airflow log** otwórz log, wybierz kolumnę obrotów i zmierzonego przepływu powietrza. Zaznacz zakres wierszy z jednego przejazdu. Dla każdej próbki moc w mechanicznych hp to przepływ w g/s podzielony przez 0,8. Moment w Nm to ta moc pomnożona przez 7121 i podzielona przez obr./min. Przy 120 g/s i 3000 obr./min wykres pokaże **150 hp i 356 Nm**. Wartości w kg/h przelicz na g/s dzieląc przez 3,6. Danych w mg/skok nie można wstawić bezpośrednio do tego wzoru.

W zakładce **Peak illustration** wpisujesz cztery znane maksima mocy i momentu dla serii i modyfikacji. Program mnoży je przez współczynniki z tabeli powyżej. To poglądowy kształt krzywych. W rzeczywistym pomiarze hamownia mierzy obciążenie i prędkość obrotową.
