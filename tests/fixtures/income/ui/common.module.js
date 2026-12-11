function createCommonUtil() {
    return {
        Submit: {
            send: function (app, id) {
                app.lookup(id).send();
            }
        }
    };
}
