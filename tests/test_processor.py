from __future__ import annotations

from decimal import Decimal

from fastapi.testclient import TestClient

from app.processor import (
    parse_br_decimal,
    parse_forecast_date,
    parse_report_html,
    process_stock_rows,
)


def test_parse_br_decimal():
    assert parse_br_decimal("46,55") == Decimal("46.55")
    assert parse_br_decimal("1.352,40") == Decimal("1352.40")
    assert parse_br_decimal("5.000,00") == Decimal("5000.00")
    assert parse_br_decimal("2,45 m²") == Decimal("2.45")
    assert parse_br_decimal("") is None


def test_parse_forecast_date():
    br, iso, has_prev, obs = parse_forecast_date("21/01/2027")
    assert br == "21/01/2027"
    assert iso == "2027-01-21"
    assert has_prev is True
    assert "21/01/2027" in obs
    assert "PREVISÃO DE PRODUÇÃO" in obs

    br2, iso2, has_prev2, obs2 = parse_forecast_date("")
    assert (br2, iso2, has_prev2, obs2) == ("", "", False, "")


def test_process_sums_only_when_all_non_metragem_columns_match():
    raw_rows = [
        # Two completely identical rows except metragem -> MUST sum (100,25 + 49,75 = 150,00)
        {
            "codigo": "IAC991012A",
            "produto": "PISO POEME IAC 991012",
            "ean": "7899896551252",
            "previsao_producao": "",
            "qualidade": "A",
            "bitola": "30",
            "tonalidade": "105",
            "lote": "0005-26",
            "metragem": "100,25",
        },
        {
            "codigo": "IAC991012A",
            "produto": "PISO POEME IAC 991012",
            "ean": "7899896551252",
            "previsao_producao": "",
            "qualidade": "A",
            "bitola": "30",
            "tonalidade": "105",
            "lote": "0005-26",
            "metragem": "49,75",
        },
        # Differs ONLY in tonalidade (106 vs 105) -> MUST NOT sum
        {
            "codigo": "IAC991012A",
            "produto": "PISO POEME IAC 991012",
            "ean": "7899896551252",
            "previsao_producao": "",
            "qualidade": "A",
            "bitola": "30",
            "tonalidade": "106",
            "lote": "0005-26",
            "metragem": "5.000,00",
        },
        # Differs ONLY in forecast date -> MUST NOT sum and MUST be highlighted
        {
            "codigo": "IAC991012A",
            "produto": "PISO POEME IAC 991012",
            "ean": "7899896551252",
            "previsao_producao": "21/01/2027",
            "qualidade": "A",
            "bitola": "30",
            "tonalidade": "105",
            "lote": "0005-26",
            "metragem": "46,55",
        },
    ]

    processed, raw_count, merged = process_stock_rows(raw_rows)
    assert raw_count == 4
    assert merged == 1
    assert len(processed) == 3

    summed_row = processed[0]
    assert summed_row["metragem"] == 150.00
    assert summed_row["linhas_agrupadas"] == 2
    assert summed_row["tem_previsao"] is False

    diff_ton_row = processed[1]
    assert diff_ton_row["tonalidade"] == "106"
    assert diff_ton_row["metragem"] == 5000.00
    assert diff_ton_row["linhas_agrupadas"] == 1

    forecast_row = processed[2]
    assert forecast_row["tem_previsao"] is True
    assert forecast_row["previsao_producao"] == "21/01/2027"
    assert "21/01/2027" in forecast_row["observacao_previsao"]
    assert forecast_row["metragem"] == 46.55


def test_parse_report_html_extracts_rows_images_and_headers():
    html = """
    <html><body>
      <div>RELATÓRIO: Estoque - REPRESENTANTE: GADIA REPRESENTACOES COMERCIAIS LTDA</div>
      <table>
        <tr>
          <th>CÃ³digo</th>
          <th>Produto</th>
          <th>EAN</th>
          <th>PrevisÃ£o de ProduÃ§Ã£o</th>
          <th>Ref</th>
          <th>Bit.</th>
          <th>Ton.</th>
          <th>Lote</th>
          <th>Saldo(MÂ²)</th>
        </tr>
        <tr>
          <td>
            <span class="produto-tooltip">
              IAC991010A
              <span class="imagem-preview">
                <img src="produto_imagem.php?cod_produto=IAC991010A&amp;ssid=abc123" />
              </span>
            </span>
          </td>
          <td><a class="produto-link" href="https://www.incopisos.com.br/incopisos/produtos?termo=991010">PISO GRAY STONE IAC 991010</a></td>
          <td>7899896547866</td>
          <td>21/01/2027</td>
          <td>A</td>
          <td>30</td>
          <td>107</td>
          <td>0006-26</td>
          <td>46,55</td>
        </tr>
        <tr>
          <td>IAC991012A</td>
          <td><a class="produto-link" href="https://www.incopisos.com.br/incopisos/produtos?termo=991012">PISO POEME IAC 991012</a></td>
          <td>7899896551252</td>
          <td>&nbsp;</td>
          <td>A</td>
          <td>30</td>
          <td>105</td>
          <td>0005-26</td>
          <td>1.352,40</td>
        </tr>
        <tr>
          <td colspan="9">PREVISÃO DE PRODUÇÃO - PRODUTOS SUJEITOS A ALTERAÇÕES DIÁRIAS SEM AVISO PRÉVIO.</td>
        </tr>
      </table>
    </body></html>
    """
    parsed = parse_report_html(
        html,
        base_url="http://portal.grupoincopisos.com.br/relatorios/rel_estoque.php",
    )
    assert "GADIA REPRESENTACOES COMERCIAIS LTDA" in parsed["representante"]
    assert parsed["headers"][0] == "Código"
    assert parsed["headers"][3] == "Previsão de Produção"
    assert len(parsed["raw_items"]) == 2
    first = parsed["raw_items"][0]
    assert first["codigo"] == "IAC991010A"
    assert first["previsao_producao"] == "21/01/2027"
    assert first["qualidade"] == "A"
    assert first["metragem"] == Decimal("46.55")
    assert first["image_src"] == "http://portal.grupoincopisos.com.br/relatorios/produto_imagem.php?cod_produto=IAC991010A&ssid=abc123"
    assert first["produto_url"] == "https://www.incopisos.com.br/incopisos/produtos?termo=991010"
    assert parsed["raw_items"][1]["previsao_producao"] == ""
    assert parsed["raw_items"][1]["qualidade"] == "A"
    assert parsed["raw_items"][1]["metragem"] == Decimal("1352.40")


def test_api_endpoints_work_with_demo_seed():
    from app.main import app

    with TestClient(app) as client:
        st = client.get("/api/status")
        assert st.status_code == 200
        st_json = st.json()
        assert "EXTRA" in st_json["filters"]["referencia"]
        assert st_json["filters"]["tamanho"] == "Todos"
        assert st_json["filters"]["marca"] == "INCOPISOS"
        assert st_json["interval_minutes"] == 15

        stock_all = client.get("/api/stock?previsao=all")
        assert stock_all.status_code == 200
        assert len(stock_all.json()["items"]) > 0

        stock = client.get("/api/stock?previsao=forecast")
        assert stock.status_code == 200
        items = stock.json()["items"]
        assert all(i["tem_previsao"] for i in items)
        assert all("PREVISÃO DE PRODUÇÃO" in i["observacao_previsao"] for i in items)

        prods = client.get("/api/products")
        assert prods.status_code == 200
        assert len(prods.json()["products"]) > 0

        csv_res = client.get("/api/export/csv")
        assert csv_res.status_code == 200
        assert "Observação Previsão" in csv_res.content.decode("utf-8-sig")

        xlsx_res = client.get("/api/export/xlsx")
        assert xlsx_res.status_code == 200
        assert xlsx_res.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )


def test_http_scraper_select_matching():
    from app.http_scraper import _pick_select_value

    ref_opts = [("A", "EXTRA"), ("B", "CIAL")]
    assert _pick_select_value(ref_opts, "EXTRA") == "A"
    assert _pick_select_value(ref_opts, "COMERCIAL") == "B"
    assert _pick_select_value(ref_opts, "CIAL") == "B"

    marca_opts = [("0", "Todas"), ("2", "Incopisos"), ("11", "Marmoceramica")]
    assert _pick_select_value(marca_opts, "INCOPISOS") == "2"
    assert _pick_select_value(marca_opts, "Incopisos") == "2"


def test_parse_report_html_extracts_dimensions_and_search_variants():
    from app.processor import dimensao_search_variants, format_dimensao, parse_report_html

    assert format_dimensao("Tamanho: 74,50 x 74,50 PR") == "74,5 x 74,5 PR"
    assert format_dimensao("Tamanho: 90,00 x 90,00") == "90 x 90"
    assert format_dimensao("18,00 x 113,00 RT") == "18 x 113 RT"

    variants = dimensao_search_variants("74,5 x 74,5 PR")
    assert "74x74" in variants
    assert "74x74 pr" in variants
    assert "74.5x74.5 pr" in variants

    html = """
    <table>
      <tr>
        <th>Código</th><th>Produto</th><th>EAN</th><th>Previsão de Produção</th>
        <th>Ref</th><th>Bit.</th><th>Ton.</th><th>Lote</th><th>Saldo(M²)</th>
      </tr>
      <tr><td colspan="7">Tamanho: 74,50 x 74,50 PR</td></tr>
      <tr>
        <td>IPR974006A</td><td>PISO CLASSIC 74</td><td>7899896547835</td><td></td>
        <td>A</td><td>30</td><td>105</td><td>0003-26</td><td>500,00</td>
      </tr>
      <tr><td colspan="7">Tamanho: 90,00 x 90,00</td></tr>
      <tr>
        <td>IAC991012A</td><td>PISO POEME 90</td><td>7899896551252</td><td></td>
        <td>A</td><td>30</td><td>106</td><td>0006-26</td><td>1.200,00</td>
      </tr>
    </table>
    """
    parsed = parse_report_html(html)
    assert len(parsed["raw_items"]) == 2
    assert parsed["raw_items"][0]["dimensao"] == "74,5 x 74,5 PR"
    assert parsed["raw_items"][1]["dimensao"] == "90 x 90"
