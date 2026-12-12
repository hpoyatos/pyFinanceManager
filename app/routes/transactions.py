from flask import Blueprint, render_template, request, redirect, url_for, flash, send_file
from werkzeug.utils import secure_filename
from io import BytesIO
from app import db
from app.models import Transacao, Conta, Categoria, Estabelecimento, TransacaoAnexo, TransacaoSplit
from app.utils.document_parser import identify_document
from datetime import datetime, timedelta
import re

bp = Blueprint('transactions', __name__)

@bp.route('/')
def index():
    conta_id = request.args.get('conta_id', type=int)
    page = request.args.get('page', 1, type=int)
    
    selected_conta = None
    transacoes_pagination = None
    
    if conta_id:
        selected_conta = Conta.query.get_or_404(conta_id)
        transacoes_pagination = Transacao.query.filter_by(conta_id=conta_id)\
            .order_by(Transacao.data.desc())\
            .paginate(page=page, per_page=30, error_out=False)
            
    contas = Conta.query.all()
    categorias = Categoria.query.all()
    estabelecimentos = Estabelecimento.query.order_by(Estabelecimento.nome).all()
    
    return render_template('transactions/index.html', 
                           transacoes_pagination=transacoes_pagination, 
                           selected_conta=selected_conta,
                           contas=contas, 
                           categorias=categorias,
                           estabelecimentos=estabelecimentos)

@bp.route('/add', methods=['POST'])
def add():
    conta_id = request.form.get('conta_id')
    tipo = request.form.get('tipo')
    data_str = request.form.get('data')
    valor = request.form.get('valor')
    descricao = request.form.get('descricao')
    estabelecimento_id = request.form.get('estabelecimento_id') or None
    categoria_id = request.form.get('categoria_id') or None
    is_previsao = 'is_previsao' in request.form
    fatura_periodo = request.form.get('fatura_periodo') or None
    observacoes = request.form.get('observacoes')
    parcela = request.form.get('parcela') or None
    
    # Se não veio parcela mas tá na descrição, vamos caçar
    import re
    if not parcela and descricao:
        match_parcela = re.search(r'\s*-\s*(?:parcela|parc|)\s*(\d+/\d+).*$', descricao, flags=re.IGNORECASE)
        if match_parcela:
            parcela = match_parcela.group(1)
            # Limpar a descrição
            descricao = re.sub(r'\s*-\s*(?:parcela|parc|)\s*\d+/\d+.*$', '', descricao, flags=re.IGNORECASE).strip()
    
    
    anexo_files = request.files.getlist('anexos')
    
    
    if conta_id and tipo and data_str and valor:
        data = datetime.strptime(data_str, '%Y-%m-%d').date()
        
        # Se n for passado categoria manualmente, mas tiver estabelecimento, puxar a do estabelecimento
        if estabelecimento_id and not categoria_id:
            estab = Estabelecimento.query.get(estabelecimento_id)
            if estab and estab.categoria_id:
                categoria_id = estab.categoria_id
                
        if tipo == 'transferencia':
            conta_destino_id = request.form.get('conta_destino_id')
            if not conta_destino_id:
                flash('Conta de destino obrigatória para transferências', 'danger')
                return redirect(url_for('transactions.index'))
                
            # Cria a Saída
            t_saida = Transacao(
                conta_id=conta_id, tipo='transferencia_saida', data=data, valor=float(valor),
                descricao=descricao or 'Transferência Enviada', estabelecimento_id=estabelecimento_id,
                categoria_id=categoria_id, conciliado=True, fatura_periodo=fatura_periodo,
                observacoes=observacoes
            )
            db.session.add(t_saida)
            
            # Cria a Entrada
            t_entrada = Transacao(
                conta_id=conta_destino_id, tipo='transferencia_entrada', data=data, valor=float(valor),
                descricao=descricao or 'Transferência Recebida', estabelecimento_id=estabelecimento_id,
                categoria_id=categoria_id, conciliado=True, fatura_periodo=fatura_periodo,
                observacoes=observacoes
            )
            db.session.add(t_entrada)
            db.session.flush()
            t_saida.transferencia_id = t_entrada.id
            t_entrada.transferencia_id = t_saida.id
        else:
            nova_transacao = Transacao(
                conta_id=conta_id,
                tipo=tipo,
                data=data,
                valor=float(valor),
                descricao=descricao,
                estabelecimento_id=estabelecimento_id,
                categoria_id=categoria_id,
                is_previsao=is_previsao,
                conciliado=False,
                fatura_periodo=fatura_periodo,
                observacoes=observacoes,
                parcela=parcela
            )
            db.session.add(nova_transacao)

            # Handle attachments for the new transaction
            for file in anexo_files:
                if file and file.filename:
                    filename = secure_filename(file.filename)
                    anexo_data = file.read()
                    
                    # Identificar documento automaticamente
                    icone, tipo_doc = identify_document(filename, anexo_data)
                    
                    novo_anexo = TransacaoAnexo(
                        transacao=nova_transacao,
                        anexo=anexo_data,
                        filename=filename,
                        tipo_documento=tipo_doc,
                        icone=icone
                    )
                    db.session.add(novo_anexo)
            
        db.session.commit()
        flash('Lançamento adicionado!', 'success')
    else:
        flash('Preencha os campos obrigatórios!', 'danger')
        
    return redirect(url_for('transactions.index'))

@bp.route('/conciliar/<int:id>')
def conciliar_manual(id):
    transacao = Transacao.query.get_or_404(id)
    transacao.conciliado = not transacao.conciliado
    db.session.commit()
    return redirect(url_for('transactions.index'))

@bp.route('/delete/<int:id>')
def delete(id):
    transacao = Transacao.query.get_or_404(id)
    next_url = request.args.get('next')
    if transacao.transferencia_vinculada:
        transacao.transferencia_vinculada.transferencia_id = None
    db.session.delete(transacao)
    db.session.commit()
    flash('Transação removida.', 'success')
    return redirect(next_url or url_for('transactions.index'))

@bp.route('/bulk_action', methods=['POST'])
def bulk_action():
    transacao_ids = request.form.getlist('transacao_ids')
    action = request.form.get('action')
    next_url = request.form.get('next')

    if not transacao_ids:
        flash('Nenhuma transação selecionada.', 'warning')
        return redirect(next_url or url_for('transactions.index'))

    ids = [int(i) for i in transacao_ids if i.isdigit()]
    transacoes = Transacao.query.filter(Transacao.id.in_(ids)).all()

    if action == 'delete':
        for t in transacoes:
            if t.transferencia_vinculada:
                t.transferencia_vinculada.transferencia_id = None
            db.session.delete(t)
        db.session.commit()
        flash(f'{len(transacoes)} transação(ões) removida(s).', 'success')
    elif action == 'change_estab_category':
        categoria_id = request.form.get('categoria_id') or None
        estab_ids = {t.estabelecimento_id for t in transacoes if t.estabelecimento_id}
        if not estab_ids:
            flash('Nenhuma das transações selecionadas possui estabelecimento vinculado.', 'warning')
        else:
            estabs = Estabelecimento.query.filter(Estabelecimento.id.in_(estab_ids)).all()
            for est in estabs:
                est.categoria_id = int(categoria_id) if categoria_id else None
            db.session.commit()
            flash(f'Categoria atualizada para {len(estabs)} estabelecimento(s).', 'success')

    return redirect(next_url or url_for('transactions.index'))

@bp.route('/edit/<int:id>', methods=['GET', 'POST'])
def edit(id):
    transacao = Transacao.query.get_or_404(id)
    next_url = request.args.get('next') or request.form.get('next')
    
    if request.method == 'POST':
        parcela = request.form.get('parcela') or None
        gerar_parcelas = 'gerar_parcelas' in request.form
        transacao.conta_id = request.form.get('conta_id')
        transacao.tipo = request.form.get('tipo')
        transacao.data = datetime.strptime(request.form.get('data'), '%Y-%m-%d').date()
        transacao.valor = request.form.get('valor')
        transacao.descricao = request.form.get('descricao')
        transacao.estabelecimento_id = request.form.get('estabelecimento_id') or None
        transacao.categoria_id = request.form.get('categoria_id') or None
        transacao.is_previsao = 'is_previsao' in request.form
        transacao.fatura_periodo = request.form.get('fatura_periodo') or None
        transacao.observacoes = request.form.get('observacoes')
        transacao.parcela = parcela

        # Processar Splits de Categoria
        split_cats = request.form.getlist('split_categoria_id')
        split_vals = request.form.getlist('split_valor')
        split_pairs = []
        for cid, sval in zip(split_cats, split_vals):
            if cid and sval:
                split_pairs.append((int(cid), float(sval)))

        if split_pairs:
            total_splits = sum(v for _, v in split_pairs)
            if abs(total_splits - float(transacao.valor)) >= 0.01:
                flash(f'A soma dos splits (R$ {total_splits:.2f}) deve ser igual ao valor da transação (R$ {float(transacao.valor):.2f}).', 'danger')
                return redirect(url_for('transactions.edit', id=transacao.id, next=next_url))
            transacao.splits.clear()
            for cid, sval in split_pairs:
                transacao.splits.append(TransacaoSplit(categoria_id=cid, valor=sval))
        else:
            transacao.splits.clear()

        # Vínculo de transferência entre contas
        link_msg = None
        if transacao.tipo in ['transferencia_saida', 'transferencia_entrada']:
            conta_destino_id = request.form.get('conta_destino_id')
            if conta_destino_id:
                conta_destino_id = int(conta_destino_id)
                tipo_oposto = 'transferencia_entrada' if transacao.tipo == 'transferencia_saida' else 'transferencia_saida'
                valor_float = float(transacao.valor)
                candidatos = Transacao.query.filter(
                    Transacao.conta_id == conta_destino_id,
                    Transacao.tipo == tipo_oposto,
                    Transacao.valor == valor_float,
                    Transacao.id != transacao.id,
                    db.or_(Transacao.transferencia_id == None, Transacao.transferencia_id == transacao.id)
                ).all()
                alvo = min(candidatos, key=lambda c: abs((c.data - transacao.data).days)) if candidatos else None
                if alvo:
                    if transacao.transferencia_vinculada and transacao.transferencia_vinculada.id != alvo.id:
                        transacao.transferencia_vinculada.transferencia_id = None
                    transacao.transferencia_id = alvo.id
                    alvo.transferencia_id = transacao.id
                    link_msg = ('Transação atualizada e vinculada à transferência correspondente!', 'success')
                else:
                    if transacao.transferencia_vinculada and transacao.transferencia_vinculada.conta_id != conta_destino_id:
                        transacao.transferencia_vinculada.transferencia_id = None
                        transacao.transferencia_id = None
                    link_msg = ('Transação atualizada, mas nenhuma transferência correspondente foi encontrada na conta selecionada.', 'warning')
        else:
            if transacao.transferencia_vinculada:
                transacao.transferencia_vinculada.transferencia_id = None
                transacao.transferencia_id = None
        
        # Salvar novos Anexos
        novos_anexos = request.files.getlist('anexos')
        for file in novos_anexos:
            if file and file.filename != '':
                filename = secure_filename(file.filename)
                content = file.read()
                tipo_doc, icone = identify_document(content, filename)
                
                novo_anexo = TransacaoAnexo(
                    transacao_id=transacao.id,
                    anexo=content,
                    filename=filename,
                    tipo_documento=tipo_doc,
                    icone=icone
                )
                db.session.add(novo_anexo)
                
        parcelas_msg = None
        if gerar_parcelas:
            match_parcela = re.fullmatch(r'(\d+)/(\d+)', parcela.strip()) if parcela else None
            if transacao.tipo not in ('despesa', 'receita'):
                parcelas_msg = ('Não foram criadas parcelas para uma transferência.', 'warning')
            elif not match_parcela:
                parcelas_msg = ('Transação atualizada. Para criar parcelas, informe a parcela no formato 1/3.', 'warning')
            else:
                parcela_atual, total_parcelas = map(int, match_parcela.groups())
                if parcela_atual < 1 or total_parcelas < parcela_atual or total_parcelas > 120:
                    parcelas_msg = ('Transação atualizada. A parcela deve estar no intervalo de 1 a 120, no formato 1/3.', 'warning')
                elif parcela_atual == total_parcelas:
                    parcelas_msg = ('Transação atualizada. Esta já é a última parcela.', 'info')
                else:
                    criadas = 0
                    existentes = 0
                    for numero_parcela in range(parcela_atual + 1, total_parcelas + 1):
                        data_parcela = transacao.data + timedelta(days=30 * (numero_parcela - parcela_atual))
                        parcela_nova = f'{numero_parcela}/{total_parcelas}'
                        existe = Transacao.query.filter_by(
                            conta_id=transacao.conta_id,
                            tipo=transacao.tipo,
                            data=data_parcela,
                            valor=float(transacao.valor),
                            descricao=transacao.descricao,
                            estabelecimento_id=transacao.estabelecimento_id,
                            categoria_id=transacao.categoria_id,
                            parcela=parcela_nova
                        ).first()
                        if existe:
                            existentes += 1
                            continue

                        db.session.add(Transacao(
                            conta_id=transacao.conta_id,
                            tipo=transacao.tipo,
                            data=data_parcela,
                            valor=float(transacao.valor),
                            descricao=transacao.descricao,
                            estabelecimento_id=transacao.estabelecimento_id,
                            categoria_id=transacao.categoria_id,
                            is_previsao=transacao.is_previsao,
                            conciliado=False,
                            fatura_periodo=data_parcela.strftime('%Y-%m') if transacao.fatura_periodo else None,
                            observacoes=transacao.observacoes,
                            parcela=parcela_nova
                        ))
                        criadas += 1
                    parcelas_msg = (
                        f'{criadas} parcela(s) futura(s) criada(s).'
                        + (f' {existentes} já existia(m) e não foram duplicada(s).' if existentes else ''),
                        'success'
                    )

        db.session.commit()
        if link_msg:
            flash(link_msg[0], link_msg[1])
        else:
            flash('Transação atualizada.', 'success')
        if parcelas_msg:
            flash(parcelas_msg[0], parcelas_msg[1])
        return redirect(next_url or url_for('transactions.index'))
        
    contas = Conta.query.all()
    categorias = Categoria.query.all()
    estabelecimentos = Estabelecimento.query.order_by(Estabelecimento.nome).all()
    return render_template('transactions/edit.html', t=transacao, contas=contas, categorias=categorias, estabelecimentos=estabelecimentos, next_url=next_url)

from flask import jsonify

@bp.route('/api/quick_add_cat', methods=['POST'])
def quick_add_cat():
    data = request.get_json()
    nome = data.get('nome') if data else request.json.get('nome')
    tipo = data.get('tipo') if data else request.json.get('tipo')
    cor = data.get('cor', '#feca57') if data else '#feca57'
    icone = data.get('icone', 'fa-solid fa-tag') if data else 'fa-solid fa-tag'
    
    if not nome or not tipo:
        return jsonify(success=False)
        
    nova_cat = Categoria(nome=nome, tipo=tipo, cor=cor, icone=icone)
    db.session.add(nova_cat)
    db.session.commit()
    return jsonify(success=True, id=nova_cat.id, nome=nova_cat.nome, cor=nova_cat.cor, icone=nova_cat.icone)

@bp.route('/download_anexo/<int:id>')
def download_anexo(id):
    anexo = TransacaoAnexo.query.get_or_404(id)
    return send_file(
        BytesIO(anexo.anexo),
        as_attachment=True,
        download_name=anexo.filename
    )

@bp.route('/delete_anexo/<int:id>')
def delete_anexo(id):
    anexo = TransacaoAnexo.query.get_or_404(id)
    transacao_id = anexo.transacao_id
    db.session.delete(anexo)
    db.session.commit()
    flash('Anexo removido.', 'success')
    next_url = request.args.get('next')
    return redirect(url_for('transactions.edit', id=transacao_id, next=next_url))

import calendar
from dateutil.relativedelta import relativedelta

@bp.route('/faturas')
@bp.route('/faturas/<periodo>')
def faturas(periodo=None):
    # helper for o() -> %02d
    def o(m):
        return f"{m:02d}"

    if not periodo:
        # Default to current month/year
        hoje = datetime.now()
        periodo = f"{hoje.year}-{o(hoje.month)}"

    try:
        ano, mes = map(int, periodo.split('-'))
        data_atual = datetime(ano, mes, 1)
    except ValueError:
        flash('Período de fatura inválido. Use ano-mes.', 'danger')
        return redirect(url_for('transactions.faturas'))
        
    prev_date = data_atual - relativedelta(months=1)
    next_date = data_atual + relativedelta(months=1)
    
    prev_periodo = f"{prev_date.year}-{o(prev_date.month)}"
    next_periodo = f"{next_date.year}-{o(next_date.month)}"
    
    # Query transactions that have this particular fatura_periodo and are from type 'cartao'
    transacoes_fatura = Transacao.query.join(Conta).filter(
        Transacao.fatura_periodo == periodo,
        Conta.tipo == 'cartao'
    ).all()
    
    # Agrupar por Conta Bancária
    contas_agrupadas = {}
    for t in transacoes_fatura:
        c_id = t.conta_id
        if c_id not in contas_agrupadas:
            contas_agrupadas[c_id] = {
                'conta': t.conta,
                'transacoes': [],
                'total': 0.0
            }
            
        contas_agrupadas[c_id]['transacoes'].append(t)
        # Se for despesa conta como +, se for receita (estorno/pgto) conta como - pra baixar fatura
        if t.tipo in ['despesa', 'transferencia_saida']:
            contas_agrupadas[c_id]['total'] += t.valor
        elif t.tipo in ['receita', 'transferencia_entrada']:
            if t.tipo == 'transferencia_entrada':
                pass # É um pagamento de fatura ou transf, não abate o "Total Gasto" na visão da fatura
            else:
                # É uma receita comum, avaliamos se é um estorno manual ou reembolso válido
                desc = (t.descricao or "").lower()
                keywords_permitidas = ["estorno", "reembolso", "ajuste credito", "credito de compra"]
                pode_subtrair = any(k in desc for k in keywords_permitidas)
                
                if pode_subtrair:
                    contas_agrupadas[c_id]['total'] -= t.valor

    return render_template('transactions/faturas.html', 
                            periodo=periodo,
                            prev_periodo=prev_periodo,
                            next_periodo=next_periodo,
                            contas_agrupadas=contas_agrupadas)

