# Pierwsza mapa

Po uruchomieniu otwiera się projekt **Workshop.bin**. Obraz ma 8192 bajty wygenerowane do ćwiczeń. Wybierz **Load response**. Pierwsza komórka ma wartość **90** przy prędkości **1000 rpm** i obciążeniu **40**.

## Zobacz, co zmienia jedna liczba

1. Kliknij dwa razy pierwszą komórkę tabeli. Wpisz **91** i zatwierdź Enterem. Widoki 2D i 3D rysują się z tych samych bajtów.
2. Wybierz **Maps → Show map in hexdump**, a następnie **8 bit** i **Hex**. Pod adresem pliku **0x82** bajty zmieniły się z **84 03** na **8E 03**. W zapisie little endian oznacza to przejście z 900 na 910. Mnożnik 0,1 przelicza je na 90 i 91.
3. Cofnij i ponów zmianę w menu **Edit**. Przez **File → Save project as** zapiszesz oryginał, edytowane bajty i definicje w jednym pliku. Polecenie **Export edited binary** zapisuje sam BIN.

## Rozpoznaj mapę bez opisu

Żeby najpierw porównać różne kształty, otwórz **Gallery.bin** z katalogu przykładów. Program odczyta z pliku cztery powierzchnie i dwie krzywe. Wybierz na przykład powierzchnię ze szczytem (**0xBA**) lub powierzchnię schodkową (**0x2A0**) i porównaj je w większym podglądzie.

Otwórz **examples/Workshop.bin** jako zwykły BIN. Edytor uruchomi rozpoznawanie i pokaże zakładkę **Potential maps**. Wpisz **11x14** w filtrze. Kliknij miniaturę powierzchni pod **0x82**, obróć duży wykres lub przejrzyj liczby w zakładce **Values**. Dwuklik dodaje wybraną propozycję do projektu. Pola wyboru pozwalają dodać kilka map naraz. Kształt pomaga znaleźć tabelę. Nazwa i jednostki wymagają opisu lub niezależnego potwierdzenia.

## Utwórz mapę z wykresu

1. Wybierz **Binary · 2D**, typ **u16** i **Little endian**. Przeciągnij od pierwszej próbki do ostatniej, aby zaznaczyć zakres. Możesz też kliknąć oba końce, jeśli pierwszy leży poza oznaczoną mapą. Pojedyncze kliknięcie wewnątrz oznaczonej mapy otwiera jej okno. Kółko myszy i gładzik przesuwają widok. Powiększenie zmienisz skrótami **Ctrl +** i **Ctrl −**, a na Macu także **Command +** i **Command −**. Zakres można zaznaczyć także od końca.
2. Żeby odtworzyć dokładnie mapę szkoleniową, wpisz **82** w **First sample**, **1B4** w **Last sample** i kliknij **Set range**. Są to adresy początków dwóch wartości 16-bitowych. Ostatni bajt mapy leży pod **0x1B5**.
3. Wybierz geometrię **11 × 14**, następnie **Create map** lub **K**. Otworzy się edytor mapy. Przez **Properties** ustawisz nazwę, mnożnik i osie. Cofnięcie tej operacji usuwa utworzoną definicję.

Żeby dobrać szerokość ręcznie, wpisz **14** w polu **Columns**. Kropkowane pionowe linie wyznaczają początki wierszy. Użyj klawiszy **W** i **M** albo strzałek przy liczniku, żeby dopasować linie do powtórzeń przebiegu. Przy niepełnym wierszu przycisk pokaże dokładny adres, do którego można wydłużyć lub skrócić zaznaczenie. **Auto** przywraca proponowane geometrie.

Z galerii możesz przejść bezpośrednio do zaznaczonej propozycji poleceniem **Show in binary 2D**. Przy powiększeniu widać dokładne granice wybranego obszaru.

![Jedenaście kolejnych wierszy mapy 11 × 14 w zaznaczonym zakresie binarnym](images/binary-range.png)

Możesz również utworzyć mapę z prostokątnego zaznaczenia w **Hexdump**. Dla tej mapy mnożnik wynosi **0,1**. Oś X zaczyna się pod **0x66**, oś Y pod **0x50**. Obie mają typ u16 little endian. Porównaj wynik z gotową mapą projektu szkoleniowego.

## Własne pliki

Gotowe pliki do pierwszego importu znajdziesz w **Help → Open teaching files folder**. Otwórz **Workshop.bin**, wczytaj **workshop.a2l** z adresem bazowym 0 i zaznacz trzy definicje. Następnie wybierz **Changes → Import Modified binary** i **Workshop-edited.bin**. W podglądzie znajdziesz zmianę jednego bajtu pod **0x82**. Możesz ją zastosować i cofnąć. W tym samym katalogu znajdziesz też paczkę JSON i przykładowy log do hamowni.

Paczki map i opisy ECU wczytasz przez **Maps → Import definitions**. Adres bazowy oznacza adres ECU odpowiadający bajtowi 0 pliku. Sprawdź pasujący wariant oprogramowania i podgląd. Zmiany z pliku dawcy wczytasz osobno w menu **Changes**, gdzie wybierasz zakresy po porównaniu bajtów.

Sposób rozpoznawania kształtu mapy i doboru szerokości wiersza opisują również materiały EVC. [Ręczne rozpoznawanie map](https://www.evc.de/en/service/q1602.asp)
