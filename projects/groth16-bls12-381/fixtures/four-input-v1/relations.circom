pragma circom 2.2.3;

template FourRelations() {
    signal input product;
    signal input shiftedProduct;
    signal input leftSquare;
    signal input rightSquare;
    signal input left;
    signal input right;
    left * right === product;
    (left + 1) * (right + 2) === shiftedProduct;
    left * left === leftSquare;
    right * right === rightSquare;
}

component main {public [product, shiftedProduct, leftSquare, rightSquare]} = FourRelations();
