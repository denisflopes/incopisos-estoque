# Painel de Estoque de Cerâmicas — Grupo Incopisos

Sistema automático que acessa o portal do **Grupo Incopisos**, seleciona o relatório **Estoque** com os filtros configurados (`Referencia = EXTRA, COMERCIAL`, `Tamanho = Todos`, `Marca = INCOPISOS`), trata os dados e exibe o resultado em um **painel web minimalista**, atualizando automaticamente **a cada 15 minutos**.

## Regras implementadas

- **Coleta automática a cada 15 minutos** via Playwright + APScheduler (também possui botão **Atualizar Agora** no painel).
- **Filtros do relatório**:
  - Relatório: `Estoque`
  - Referência: `EXTRA` e `COMERCIAL` (`FILTER_REFERENCIA=EXTRA,COMERCIAL`)
  - Tamanho: `Todos`
  - Marca: `INCOPISOS`
- **Tratamento e soma exata**:
  - A metragem (m²) só é somada quando **todas as demais colunas da linha são idênticas** (código, produto, EAN, previsão de produção, tipo, bitola, tonalidade, lote e eventuais colunas extras).
  - Quando ocorre soma de linhas idênticas, o painel sinaliza com um selo `∑ N`.
- **Previsão de produção em destaque**:
  - Itens que possuem data de previsão de produção **permanecem incluídos no estoque** e recebem destaque visual em âmbar + observação explícita da data na tabela, no resumo de KPIs e nas exportações Excel/CSV.
- **Exportação**: download direto em **Excel (`.xlsx`)** (com formatação e destaque das previsões) e **CSV**.

## Como configurar e rodar

1. Abra o arquivo `.env` na pasta do projeto e preencha suas credenciais:
   ```env
   PORTAL_USER=seu_usuario
   PORTAL_PASSWORD=sua_senha
   PORTAL_SISTEMA=PED
   ```
   *(Você não precisa reiniciar o servidor após salvar o `.env` — basta clicar em **Atualizar Agora** no painel.)*

2. Instale as dependências (apenas na primeira vez):
   ```powershell
   uv sync
   ```

3. Inicie o painel web (dê duplo clique em `iniciar.bat` ou execute):
   ```powershell
   uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

4. Acesse no navegador: `http://127.0.0.1:8000`

## Diagnóstico

Caso o portal mude de layout ou recuse o login, o coletor salva automaticamente um print e o HTML da tela em `data/debug/last_error.png` e `data/debug/last_error.html` para ajuste rápido.
